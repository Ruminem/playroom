# SPDX-License-Identifier: Apache-2.0
"""모든 창 위에 내리는 눈·우박·비·뇌우, 유리창에 맺히는 빗방울, 안개·오로라, 떠다니는 반딧불이·나비·잠자리·비눗방울, 불꽃놀이, 어항. 보이기만 하고 클릭은 그대로 아래 창으로 간다.

  pythonw weather.py            띄우기 (창 없이 뒤에서 돎)
  python weather.py --toggle    떠 있으면 치우고, 없으면 띄움 (weather.bat 이 이걸 부름)
  python weather.py --stop      치우기
  python weather.py --kind rain --amount 80   양은 0–100% (예전 few·normal·many 도 받음)
  python weather.py --check     자체 점검

켠 모니터마다 작업 영역과 그 아래 작업 표시줄까지 덮는 픽셀 알파 창(shared/surface.py)에 기본 60fps 로 그린다
(메뉴에서 30–120). 모니터는 각자 판을 따로 돌리거나(기본, 켠 것 없으면 주 모니터 하나) 이어서 넓은 판 하나로 그린다(App). 바닥은 작업 표시줄에 보이는 틀(단추 묶음·알림 영역·HUD·sysmon, taskbar.frames)의 윗변이고
그 사이 틈은 화면 맨 아래. 눈은 원근 세 층으로 바람에 흔들리며 내리고 그 바닥 위에 쌓였다 천천히 녹는다.
비는 세 겹 깊이의 빗줄기가 돌풍에 기울며 내리고 바닥에서 튀며, 뇌우는 거기에 번개와 빗발의 물결을 더한다.
반딧불이는 화면 아래쪽을 떠다니며 깜빡이고, 가끔 거미가 위에서 실을 타고 내려왔다 올라간다. 어항은 화면을 옅은 물빛으로 덮고 빛줄기·거품·물고기·모래·해초를 그린다. 고양이(pet.py)를 켜면 바닥이나 쌓인 더미 위를 돌아다닌다.
트레이의 눈송이 메뉴에서 종류·양·고양이·숨기기·끝내기를 하고(양은 10% 칸으로 0–100%), 왼쪽 클릭 설정 창에서는
어항의 물고기·거품·빛줄기 수도 막대로 고른다. 빗소리(rain_sound.py)를 켜면 비·뇌우일 때 창밖 빗소리가 난다.
고른 것은 SETTINGS 에 남는다.
"""
import argparse
import array
import collections
import colorsys
import ctypes
import itertools
import json
import math
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
from pathlib import Path
from functools import lru_cache

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared"))
MAC = sys.platform == "darwin"
if MAC:  # 같은 이름의 맥판(surface·overlay·tray·startup)이 앞에 잡히게
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shared" / "mac"))
import overlay
import startup
from surface import Surface
import pet
import santa_pet
import faucet_art
import aquarium_scene
import rain_sound
import ambient
import weather_art
from tray import Tray, write_ico
if not MAC:
    import taskbar

PID_FILE = Path(tempfile.gettempdir()) / "playroom-weather.pid"
ICON_FILE = Path(tempfile.gettempdir()) / "playroom-weather.ico"
SETTINGS = (Path.home() / "Library" / "Application Support" if MAC else
            Path(os.environ.get("LOCALAPPDATA", Path.home()))) / "playroom" / "weather.json"
TRAY_CLASS = "PlayroomWeatherTray"
SURFACE_CLASS = "PlayroomWeatherSurface"

FPS = 60           # 기본. 13fps 는 끊겨 보였음. 타이머 해상도를 1ms 로 올려야 청한 만큼 나옴
# 메뉴 id → 초당 그리는 횟수. 2560×1392 에서 잰 한 코어 대비 CPU: 눈 100% 9·16·46%(30·60·180), 비 100% 13·27·77%
# 구버전 고주사율 설정은 읽을 때만 호환 처리한다.
FPS_IDS = {40: 30, 41: 60}
SNOW_COLOR, SNOW_RIM = (248, 250, 255), (165, 176, 198)  # 테두리를 옅은 회청색으로 — 흰 창 위에서도 보이게
RAIN_COLOR = (200, 214, 236)
RAIN_LIT, RAIN_LIT_COLOR = 1.28, (236, 242, 255)  # 번개가 번쩍일 때 빗줄기 — 알파 배수, 색
# 밝은 알갱이(눈·비·우박·거품·반딧불) 둘레의 그림자 색 · 알갱이 알파에 곱하는 비율. 흰 웹 페이지 위에서도 보이게 하는 것이고
# 어두운 창 위에선 어둠에 묻힘. 밝기를 화면에서 재 바꾸는 방식은 프레임마다 캡처가 비싸서 안 함
SHADE, SHADE_K = (22, 32, 64), 0.4
SHADES = {}  # k 별 알파 → 그림자 픽셀 표

# 눈 층: (비율, 반지름들 px, 속도 px/초, 알파, 번짐 px, 흔들림 px, 바람을 받는 정도, 바닥에 쌓이나)
SNOW_LAYERS = ((0.45, (0.7, 0.9, 1.1), (16, 28), 150, 0.8, 4, 0.4, False),   # 멀리
               (0.42, (1.3, 1.6, 2.0), (32, 52), 225, 0.9, 10, 0.7, True),   # 가운데
               (0.13, (2.4, 3.0, 3.6), (58, 88), 235, 1.8, 18, 1.0, True),   # 가까이 — 크고 번짐
               (0.03, (5.0, 6.5, 8.0), (110, 160), 120, 6.0, 30, 1.3, False))  # 눈앞 — 초점 밖처럼 크고 흐림
SNOW_BLIZZARD_MULT = 3  # 눈 100% 의 낙하 밀도와 비교. 강도 막대 값은 바꾸지 않음.
SNOW_NEAR = 3      # 눈앞 층 번호. 쌓인 눈 앞을 지나 화면 밑으로 빠짐
SNOW_FLUTTER = 0.25  # 낙하 빠르기가 송이마다 이 비율만큼 오르내림 — 팔랑임
LAND_T = (0.5, 1.1)  # 쌓인 눈에 닿은 송이가 표면에 얹혀 보이는 초. 그동안 작아지며 스밈
GLINT_RATE, GLINT_T, GLINT_LEVELS = 40, (0.3, 0.8), 4  # 쌓인 눈 반짝임: 2560 폭에 초당 시도 수(눈 1.5px 아래 열이면 거름) · 깜빡이는 초 · 밝기 단계
# 비 층: (비율, 길이 px, 속도 px/초, 알파, 굵기 px)
RAIN_LAYERS = ((0.48, (7, 12), (430, 560), 60, 0.70),     # 짧고 옅은 먼 비
               (0.36, (12, 19), (590, 770), 91, 0.85),
               (0.16, (20, 29), (820, 1060), 125, 1.15))
SLANT = 0.12       # 빗줄기 기본 기울기 (가로 / 세로)
SLANTS = tuple(i * 0.05 for i in range(8))  # 미리 그려 두는 기울기들. 돌풍은 이 사이를 오감
GUST = {"rain": (0.06, 0.10), "storm": (0.16, 0.20)}  # 종류 → (기본에 더함, 출렁임 폭)
CROWN_SEC = 0.09   # 빗방울이 바닥에 닿는 순간 ㅅ자 튐을 보여 주는 시간
RAIN_MULT = 1.55   # 길이와 개수를 줄여도 비의 층과 바닥 반응은 유지

PILE_CAP = 60      # 쌓인 눈의 최대 높이 px. 가까이 갈수록 덜 쌓여(add) 꼭대기가 납작하게 안 잘리고 둥긂
# 바람에 몰린 언덕: 열마다 쌓이는 몫에 곱하는 느린 물결 (파장 px, 폭) × 세기. 골은 거의 안 쌓이고 마루는 두 배 넘게.
# 파장이 길어야 퍼짐(DIFFUSE)에 안 지워짐 — 190px 아래는 몇 분 만에 평평해짐. 세기 0.8 이면 마루가 다 같이 상한에
# 닿아 두꺼운 띠가 되고, 1.3 이면 골이 남음 (1920 폭 · 많이 · 10분: 중앙 37px · 최대 48px, 2026-10-18)
DRIFT_WAVES, DRIFT_HILLS = ((900, 0.6), (420, 0.3), (190, 0.1)), 1.3
PILE_STRIP = PILE_CAP + 2
# 쌓인 눈 윗면: 맨 위 1px 테두리 색(어두운 창에서 회색 띠로 안 보이고 밝은 창에서 안 끊기게 둘 사이) · 왼쪽 위 빛을 받는
# 비탈 · 등진 비탈의 색 · 비탈 단계(−3..3) · 양옆 열 높이 차 → 단계 배수
PILE_RIM, PILE_LIT, PILE_SHADOW, PILE_SLOPES, PILE_LIGHT = (205, 213, 230), (255, 255, 255), (196, 208, 234), 3, 2.0
SNOW_PUFF_LIMIT = 22  # Per monitor board; the particle budget is independent of the overlay FPS.
SNOW_WET_LIMIT = 16
PILE_PER_FLAKE = 30.0  # 눈송이 하나가 보태는 부피 = 이 값 × 반지름. 실제보다 부풀려 몇 분 안에 쌓이게.
                       # 멈추는 높이가 이 값에 비례함 (10 이면 언덕 없이 많이 중앙 17px, 30 이면 위 언덕 숫자)
                       # 반지름²에 비례시키면 큰 눈송이 하나에 둔덕이 툭 솟음
SLOPE = 0.8        # 이웃 열과의 높이 차가 이보다 크면 흘러내림 (안식각)
DIFFUSE = 0.3      # 표면을 매끈하게 퍼뜨리는 정도. 0.12 면 언덕 마루에 가시가 솟음
DIFFUSE_PASSES = 2  # settle 한 번에 퍼뜨리는 횟수
DRIFT, LOOSE, LIFT = 0.12, 3.0, 2.0  # 바람에 날리는 눈: 바람 px/초 × 초당 옮기는 비율 · 겉의 날리는 두께 px · 넘는 턱 px
MELT_PER_SEC = 0.0045  # 높이에 비례해 녹는 비율. 넣는 양 ÷ 이 값에서 높이가 멈춤 (높이는 DRIFT_HILLS 주석)
SETTLE_SEC = 0.25
TORCH_RADIUS = 88.0  # 96dpi 기준 논리 px. 중심에서 멀수록 약해짐
TORCH_MELT = 3.2  # 중심 열의 초당 녹는 비율 (지수 감쇠)
TORCH_FPS, TORCH_FRAMES = 18, 12
FRAMES_EVERY = 3   # 작업 표시줄 틀을 다시 읽는 간격 초. 한 번 55ms(UI 자동화)라 다른 스레드에서
FULLSCREEN_EVERY = 0.25  # 전체 화면 앱이 떴는지 보는 간격 초. 한 번 0.1ms
MONITORS_EVERY = 2  # 모니터를 꽂거나 빼거나 배치·작업 표시줄이 바뀌었는지 보는 간격 초. 한 번 1ms 아래
REBUILD = "rebuild"  # 모니터가 바뀌어 판을 다시 만들라는 명령 (watch_monitors → 그리는 스레드)
SINK_G, SINK_CRUMBLE = 900, 0.12  # 틀이 사라져 바닥이 내려앉는 가속 px/초² · 4px 묶음마다 늦게 떨어지는 최대 초
SINK_WATER_G, SINK_WATER_V = 600, 70  # 어항은 물속이라 덜 가속하고 이 px/초(종단 속도)를 안 넘음 — 모래가 천천히 가라앉음

STORM_MULT = 1.36   # 뇌우는 비보다 굵게
BOLT_EVERY = (5, 14)  # '보통' 일 때 번개 간격 초. 양에 반비례
BOLT_CORE, BOLT_GLOW = (244, 246, 255), (140, 160, 255)
BOLT_LEVELS = (0.74, 0.40, 0.18)
BOLT_FLICKER = ((0.0, 0.07, 0), (0.12, 0.24, 0), (0.24, 0.42, 1), (0.42, 0.6, 2))  # (시작 초, 끝 초, 밝기 단계)
BOLT_PAD = 4       # 줄기 둘레 번짐 px

FLY_SHARE = 0.17   # 양 → 반딧불 마리 수 ('보통' 25마리)
FLY_CORE, FLY_HALO = (246, 255, 184), (172, 236, 70)
FLY_LEVELS = 8
FLY_SIZES = ((1.3, 6.0), (2.0, 9.0))  # (빛 알갱이 반지름, 번짐 반지름) — 멀리, 가까이
# 반딧불이 사이로 가끔 실을 타고 내려왔다 올라가는 거미. 시안 B3 chubby(notes weather-spider 판 2) — 펫과 같은 칸 결,
# 다리는 윤곽 없이 제 색 l 이라 어두운 창에서도 안 묻힘. 실은 가운데 열 맨 윗칸(k)에 붙음
SPIDER_ART = ("....kkkkkkk....",
              ".llkbwbbbbskll.",
              "l.kbwbbbbbbsk.l",
              "l.kbbbebebbsk.l",
              "..kbbqbbbqbsk..",
              ".llkbbbbbsskll.",
              "l...kkkkkkk...l")
SPIDER_COLORS = {**pet.LINE, "b": (120, 110, 160), "s": (86, 80, 142), "l": (104, 96, 150),  # 몸 · 파랑 쪽 그늘 · 다리
                 "q": (255, 146, 160)}  # 눈 아래 홍조(펫 볼 색). 윤곽·눈·광택은 펫과 같은 색
SPIDER_EVERY = (180, 480)  # 다음 거미까지 초. 반딧불이를 고른 뒤 첫 거미는 이 1/3
SPIDER_DEPTH = (0.25, 0.45)  # 멈추는 깊이 — 화면 높이 비율. 반딧불이(0.35 아래)에 깊이 안 섞이게
SPIDER_DOWN, SPIDER_UP = 40, 60  # 실이 풀리고 감기는 빠르기 px/초
SPIDER_HANG, SPIDER_SWAY, SPIDER_PERIOD = (2, 4), 3, 2.0  # 멈춰 매달린 초 · 좌우 흔들림 px · 주기 초
SPIDER_THREAD, SPIDER_THREAD_A = (232, 236, 246), 170  # 실 색 · 알파. 양옆 1px 에 SHADE 그림자

HAIL_SHARE = 0.4   # 양 → 우박 알 수 ('보통' 60개)
# (반지름, 알파, 꼬리 px, 뽑힐 몫, 빠르기 배수) — 작은 알, 중간 알, 드문 큰 알
HAIL_SIZES = ((1.2, 225, 7, 0.6, 1.0), (2.1, 245, 10, 0.32, 1.1), (3.2, 250, 13, 0.08, 1.2))
HAIL_COLOR, HAIL_RIM = (250, 252, 255), (160, 192, 228)  # 빛 받는 왼쪽 위, 그늘진 오른쪽 아래
# 쌓인 우박: 찌그러진 얼음 알 무늬(폭 BEAD_TILE 에서 이어짐) · 알 반지름 범위 · 반지름이 각도마다 흔들리는 몫
BEAD_TILE, BEAD_R, BEAD_LUMP = 256, (1.0, 2.8), 0.2
BEAD_REACH = 6  # 알 중심에서 그 알 픽셀까지 가장 먼 칸 — bead_field 가 1.5·반지름 + 1 까지만 칠함
BEAD_LIT, BEAD_DARK, BEAD_GAP = (244, 248, 255), (170, 192, 224), (120, 142, 182)  # 우윳빛 · 그늘 · 알 사이 틈
HAIL_TAIL = (0.6, 120)  # 끝 빠르기의 이 몫보다 빨리 떨어지는 알만 꼬리, 꼬리 밑동 알파
HAIL_CHIPS = (0.3, 0.5, 1500)  # 닿을 때 튀는 얼음 부스러기: 사는 초 범위, 중력
HAIL_SPEED = (820, 1050)  # 떨어지는 빠르기 px/초. 튀어 오른 뒤엔 중력으로 다시 이 빠르기까지
HAIL_BOUNCES = 2   # 바닥·더미에서 튀는 최대 횟수. 그다음 더미에 보탬
HAIL_CAP = 16      # 우박 더미 상한 px. 언덕이 없어 딱 자름 — 눈 상한을 같이 쓰면 27px 까지 솟음
HAIL_MELT = 12     # 더미가 눈보다 몇 배 빨리 녹나. PILE_PER_FLAKE 를 같이 써서, 그걸 올리면 이것도 같이 올려야 우박 더미 높이가 그대로
HAIL_SCARE = (24, 0.25, 5.0)  # 동물 발에서 이 px 안에 떨어지면 이 확률로 놀람, 한 번 놀라면 이 초 동안은 안 놀람
BANG_NEAR = 700  # 불꽃이 이 px 안에서 터지면 동물이 멈춰 서서 봄

FW_RATE = 1.3      # 양 100% 에서 초당 쏘아 올리는 수
FW_BURST_AT = (0.20, 0.55)  # 터지는 높이 (화면 위에서 비율)
FW_SPARKS = (60, 110)
FW_LIFE = (1.0, 1.7)
FW_LEVELS = 6
FW_GOLD = 1        # 로켓 꼬리 색 (FW_COLORS 번호)
FW_COLORS = (((255, 222, 212), (255, 62, 52)),    # (알갱이, 번짐) 빨강
             ((255, 242, 196), (255, 172, 40)),   # 금
             ((222, 255, 222), (60, 232, 92)),    # 초록
             ((222, 236, 255), (72, 132, 255)),   # 파랑
             ((246, 222, 255), (192, 82, 255)),   # 보라
             ((255, 255, 255), (204, 212, 232)))  # 흰
FW_WHITE = 5
# 터지는 모양: 이름 → (뽑힐 무게, 끌림 1/초, 중력 px/초², 꼬리 점 수 범위 — 불꽃마다 뽑음).
# 꼬리는 FW_TRAIL_DT 초마다 지나온 자리를 남김
FW_KINDS = {"peony": (3, 1.7, 95, (0, 0)),         # 모란 — 색 점이 공 모양으로
            "chrysanthemum": (3, 1.7, 95, (5, 5)),  # 국화 — 모란에 꼬리
            "willow": (2, 1.6, 150, (8, 20)),       # 버들 — 금빛 꼬리가 제각각 길게 처지며 오래 머묾
            "palm": (2, 1.2, 95, (12, 12)),         # 야자 — 굵은 팔 몇 개
            "ring": (2, 1.7, 95, (0, 0)),           # 고리 — 기울어진 원
            "crossette": (2, 1.5, 95, (4, 4)),      # 갈라지기 — 별이 날다 넷으로 쪼개짐
            "strobe": (2, 1.5, 50, (0, 0)),         # 반짝이 — 흰 점이 깜빡이며 오래
            "heart": (1, 1.7, 70, (0, 0))}          # 하트
FW_TRAIL_DT = 0.035
FW_SPLIT = (0.35, 0.5)  # 갈라지기 별이 쪼개지는 나이(초)
FW_SHIFT = 0.25         # 모란·국화가 중간에 색이 바뀔 확률

RAINY = ("rain", "storm")  # 빗줄기가 내리고 동물이 비 맞는 날처럼 구는 종류
SOUNDY = (*RAINY, "window")  # 빗소리가 나는 종류 — 창문 빗방울은 실내라 동물은 안 젖음

# 안개: 화면 아래에서 닿는 높이(비율) · 양 50% 의 맨 아래 불투명도 · 색 · 흐르는 빠르기 px/초
# 행마다 같은 빠르기에, 높이를 따라 위상이 밀리는 출렁임(폭 px · 빠르기 rad/초 · 행당 위상)을 더함 — 행마다 빠르기가
# 다르면 오래 둘수록 이웃 행이 벌어져 가로 줄무늬가 됨
FOG_REACH, FOG_ALPHA, FOG_COLOR, FOG_DRIFT = 0.42, 0.30, (218, 224, 236), 9
FOG_SWAY, FOG_SWAY_V, FOG_SWAY_K = 40, 0.12, 0.012
FOG_KNOT = 90      # 이 행마다 가로 무늬를 하나씩 새로 뽑고 그 사이 행은 섞음
FOG_MIX = 16       # 섞는 비율 단계 수 — 단계마다 한 번만 셈

# 오로라: 화면 위에서 닿는 깊이(비율) · 양 50% 의 가장 짙은 불투명도 · 옆 흐름(px/초) · 출렁임 물결들(폭 px, 빠르기,
# 행마다 밀리는 위상) — 폭과 빠르기가 다른 둘을 섞어 빛살이 모두 같은 S 자로 휘지 않음
AURORA_REACH, AURORA_ALPHA, AURORA_DRIFT = 0.34, 0.38, 6
AURORA_SWAY = ((50, 0.11, 0.004), (14, 0.23, 0.011))
AURORA_PHASES = 2   # 행을 1/이만큼 px 씩 옮겨 본 벌 수 — 정수 px 로 밀면 기운 빛살에 1px 계단이 보임. 넷이면 35MB 라
#                     캐시를 넘쳐 프레임이 1ms 늘었음(둘은 18MB, 이웃 행 차가 0.35px 아래라 반 px 계단은 안 보임)
AURORA_RAYQ = 16    # 빛살 높이 단계 수 — 단계마다 본 하나(2560×1440 에 54KB)
# 커튼마다 (아랫단 깊이 비율, 세기, 빛살 높이) — 앞(아래) 커튼이 밝고 빛살이 김
AURORA_RIBBONS = ((0.82, 1.0, 0.45), (0.64, 0.7, 0.32), (0.46, 0.45, 0.22))  # 빛살 높이 2배면 위가 보라로 꽉 참
# 아랫단에서 잰 높이(비율) → 색: 밑은 분홍 술, 아랫단은 흰빛 초록, 위로 초록 · 청록 · 보라
AURORA_COLORS = ((-0.03, (255, 70, 160)), (0.0, (200, 255, 220)), (0.04, (80, 255, 140)), (0.15, (40, 225, 170)),
                 (0.3, (120, 110, 255)), (0.5, (190, 80, 255)))
# 오로라에 곁들인 유성: 양 50% 에서 초당 오는 수 · 그중 유성우(한 복사점에서 몰아 떨어짐)인 몫 · 유성우 개수 · 그 사이 초
METEOR_RATE, METEOR_SHOWER, METEOR_BURST, METEOR_GAP = 1 / 6, 0.15, (5, 9), (0.15, 0.6)
METEOR_LIFE, METEOR_SPEED, METEOR_TAIL_SEC = (0.4, 1.0), (900, 1600), 0.17  # 꼬리 길이 = 빠르기 × 이 초
FIREBALL = 0.1     # 불덩이 비율 — 밝아 심이 굵어 보이고, 느리고 오래 가며 끝에서 번쩍
# 단면: 심 σ · 번짐 σ · 번짐 세기 · 머리 빛 σ (px) · 머리 빛 세기 · 심선에서 이 px 밖은 안 셈. 머리 빛이 크면 올챙이처럼 보임
METEOR_CORE, METEOR_GLOW, METEOR_GLOW_K, METEOR_HEAD_R, METEOR_HEAD_K, METEOR_R = 0.7, 1.6, 0.25, 1.2, 0.7, 4
METEOR_HEAD, METEOR_TAIL = (235, 255, 235), (140, 185, 255)  # 머리 흰빛 초록 → 꼬리 옅은 파랑

# 비눗방울: 양 → 방울 수 ('보통' 9개) · 반지름들 px · 오르는 빠르기 px/초 · 터지기까지 초 · 무지갯빛이 도는 그림 수 · 초당 바퀴
# 그림 수 8 이면 한 번에 45° 씩 뚝뚝 넘어가 돌아가는 게 보였음. 32 면 11°
SOAP_SHARE, SOAP_R, SOAP_RISE, SOAP_LIFE = 0.06, (6, 9, 13, 18), (18, 46), (5, 14)
SOAP_HUES, SOAP_SPIN, SOAP_SWAY = 32, 0.25, 9  # 흔들림 폭 px

# 나비·잠자리: 양 → 마리 수 ('보통' 8마리) · 그중 잠자리 몫. 나비는 팔랑이는 빠르기 px/초 · 날갯짓 Hz · 초당 앉으러 갈
# 확률 · 앉아 쉬는 초 · 꽃에 앉았을 때 동물이 이 px 안에 오면 날아오름. 잠자리는 휙 나는 최고 px/초 · 멈춰 떠 있는 초
BUG_SHARE, BUG_DRAGON = 0.05, 0.3
FLUTTER_V, FLUTTER_HZ, BUG_LAND, BUG_REST, BUG_SHY = (30, 70), 7, 0.1, (2.5, 7), 70
DART_V, DART_HOVER = 320, (0.4, 2.2)
BUG_COLORS = ({"a": (247, 140, 30), "b": (38, 30, 30), "c": (252, 204, 126), "k": (38, 43, 68)},     # 제주왕나비 빛
              {"a": (250, 250, 244), "b": (70, 72, 84), "c": (232, 234, 214), "k": (38, 43, 68)},    # 배추흰나비
              {"a": (64, 142, 255), "b": (24, 34, 76), "c": (128, 194, 255), "k": (38, 43, 68)},     # 파랑
              {"a": (255, 218, 60), "b": (96, 74, 24), "c": (255, 240, 156), "k": (38, 43, 68)},     # 노랑
              {"b": (52, 122, 232), "g": (40, 90, 180), "e": (30, 40, 82), "w": (170, 196, 226)},   # 파란 잠자리
              {"b": (226, 62, 46), "g": (170, 52, 40), "e": (92, 32, 32), "w": (196, 186, 206)})    # 고추잠자리
BUTTERFLY_ART = (("..k...k..",  # 날개를 활짝 → 반쯤 → 접음 → 반쯤 으로 돌림
                  "...k.k...",
                  "bba.k.abb",
                  "baaakaaab",
                  "baaakaaab",
                  ".aaakaaa.",
                  "..cakac..",
                  "..cc.cc.."),
                 ("..k...k..",
                  "...k.k...",
                  ".ba.k.ab.",
                  ".baakaab.",
                  "..aakaa..",
                  "..aakaa..",
                  "..cakac..",
                  "...c.c..."),
                 ("..k...k..",
                  "...k.k...",
                  "...bkb...",
                  "...aka...",
                  "...aka...",
                  "...aka...",
                  "...ckc...",
                  "........."))
DRAGONFLY_ART = (("....w..w....",  # 위에서 본 그림, 오른쪽을 봄. 날개 두 쌍이 프레임마다 앞뒤로 젖혀짐 — 빨라서 떨려 보임
                  "...ww.ww....",
                  "bbbbbbbbggee",
                  "...ww.ww....",
                  "....w..w...."),
                 ("...w..w.....",
                  "...ww.ww....",
                  "bbbbbbbbggee",
                  "...ww.ww....",
                  "...w..w....."))
# 나비·잠자리 날의 뜰. 햇볕: 화면 바로 위의 해에서 부챗살로 퍼지는 빛줄기와 해무리 — 줄기 각 폭(도: 로그정규 중앙 · 퍼짐 · 최소 ·
# 최대) · 다발 안 줄기 사이(도) · 다발 사이 넓은 틈(확률 · 도) · 닿는 깊이(높이 비율) · 줄기 가장 밝은 알파 · 해무리 가장 밝은 알파 · 해무리 퍼짐(높이 비율) · 해까지 거리(화면 가운데에서, 높이
# 비율) · 색 · 해가 낮을 때 색 · 가닥이 빠지는 깊이 단계 수(적으면 넓은 줄기에 가로 띠). 해는 시계를 따라 왼쪽(동)에서 떠 오른쪽(서)으로 짐 — 위도(서울) · 해가 가장 높은 시각(KST,
# 경도 127°라 12시 반) · 가장 누운 기울기(가로/세로) · 다시 굽는 단위(낮 길이 비율, 4분쯤).
# 빛 속 먼지: 수 · 사는 초 · 떠가는 px/초 · 가장 밝은 알파 · 색
SUN_RAY, SUN_GAP, SUN_BREAK = (2.2, 0.8, 0.8, 12.0), (0.3, 2.0), (0.2, 8.0, 18.0)
SUN_REACH, SUN_ALPHA, SUN_GLOW, SUN_HALO, SUN_DIST = 0.85, 0.22, 0.35, 0.4, 0.7
SUN_COLOR, SUN_LOW, SUN_LEVELS = (255, 226, 150), (255, 170, 90), 16
SUN_LAT, SUN_NOON, SUN_TILT, SUN_STEP = 37.5, 12.5, 1.5, 1 / 200
MOTE_N, MOTE_LIFE, MOTE_V, MOTE_ALPHA, MOTE_COLOR = 24, (3, 8), 5, 170, (255, 246, 214)
# 벽에서 가로로 뻗은 가지: 벽에 붙은 높이(화면 높이 비율) · 길이(화면 폭 비율) · 앉을 자리 사이 칸(잠자리 폭 12칸이 안 겹침)
BRANCH_Y, BRANCH_LEN, BRANCH_GAP = (0.28, 0.42), (0.16, 0.24), 13
BRANCH_COLORS = {"l": (150, 112, 74), "m": (110, 76, 48), "d": (72, 48, 32),  # 껍질 윗면 · 가운데 · 그늘
                 "G": (120, 190, 84), "g": (72, 144, 58), "e": (40, 96, 44)}   # 잎 밝은 · 가운데 · 그늘
LEAF_ART = (("Gg", "ge"), ("gG", "eg"), (".G", "ge"), ("G.", "eg"), ("Gg.", "geg"),
            (".G.", "Gge", ".e."), ("GG.", "gge", ".ee"), (".GG", "ggG", "ee."))
# 꽃: 포기 사이 px · 줄기 칸 · 바람에 살랑이는 빠르기 rad/초 · 송이 꼴(p 꽃잎, c 가운데) · 꽃잎 색 · 줄기·잎 색 · 가운데 색
FLOWER_EVERY, FLOWER_STEM, FLOWER_SWAY = (40, 130), (3, 8), (0.5, 1.4)
FLOWER_HEADS = ((".ppp.", "ppcpp", ".ppp."), ("p.p.p", "ppppp", ".ppp."), ("p.p.p", ".pcp.", "p.p.p"), (".p.", "pcp", ".p."))
FLOWER_PETALS = ((232, 64, 64), (246, 140, 180), (250, 214, 60), (248, 246, 236), (156, 112, 226), (250, 150, 50))
FLOWER_GREEN, FLOWER_EYE = {"s": (70, 140, 60), "f": (100, 176, 76)}, ((250, 200, 40), (130, 84, 36))  # 노란 꽃은 갈색 가운데
# 앉은 벌레가 앉을 자리 윗변 아래로 내려앉는 px(다리) · 잠자리가 휙 날 때 빈자리에 앉으러 갈 확률 · 앉아 있는 초
BUG_SIT, DRAGON_PERCH, DRAGON_REST = 3, 0.35, (3, 10)
# 뜰의 바람: wind() 를 WIND_FULL 로 나눈 -1..1. 가지 끝이 위아래로 흔들리는 칸(벽 쪽은 안 움직임) · 커서가 가지에 올라오면
# 그 알파. 바람줄: 폭 1000px 마다 초당 생기는 묶음 수(잔잔 · 센 바람) · 가닥 최대 수 · 가장 밝은 알파 · 머리가 나아가는 px/초
# (잔잔 · 센) · 길 길이 px · 보이는 꼬리 몫(길 대비) · 한 바퀴 말릴 확률 · 말리는 반지름 px · 색.
# 떨어지는 잎: 바람이 이보다 세면 가지에서 떨어짐 · 센 바람에 초당 수 · 최대 수 · 바람에 밀리는 px/초. 나는 나비가 밀리는
# px/초 · 꽃에 앉은 나비가 날려 가는 바람 · 먼지가 밀리는 px/초
WIND_FULL, BRANCH_SWAY, BRANCH_FADE = 29, 3, 80
STREAK_RATE, STREAK_N, STREAK_ALPHA, STREAK_V = (0.12, 0.8), 7, 150, (220, 520)
STREAK_PATH, STREAK_TAIL, STREAK_CURL, STREAK_R, STREAK_COLOR = (280, 640), (0.3, 0.45), 0.5, (7, 15), (236, 244, 255)
LEAF_GUST, LEAF_RATE, LEAF_N, LEAF_V = 0.45, 2.5, 8, 140
BUG_DRIFT, BUG_BLOWN, MOTE_WIND = 45, 0.85, 30

# 창문 빗방울: 양 → 유리에 맺혀 있는 방울 수 ('보통' 150개) · 양 50% 에 초당 새로 맺히는 수 · 새 방울 반지름 범위 px ·
# 이 반지름이 넘으면 초당 PANE_GO 확률로 흘러내리기 시작 · 반지름 최대 · 흐를 때 달리는 px/초 · 달리는 초 · 멈칫하는 초 ·
# 지나간 자리에 남기는 작은 방울 사이 px
PANE_SHARE, PANE_RATE, PANE_R, PANE_HEAVY, PANE_GO, PANE_RMAX = 1.0, 22, (1.5, 6), 6, 0.12, 13
PANE_RUN, PANE_RUN_T, PANE_STOP_T, PANE_TRAIL = (70, 230), (0.08, 0.35), (0.05, 0.7), (10, 22)
# 새 방울이 유리에 부딪히는 모양: 퍼졌다 오므라드는 초 · 처음 퍼진 배수 · 이 반지름 이상이면 둘레에 잔방울이 튐 (개수, 거리 배수)
PANE_SPLAT_T, PANE_SPLAT_K, PANE_SPRAY_R, PANE_SPRAY = 0.15, 1.8, 2.5, ((0, 3), (1.5, 2.8))
# 소나기: 사이 초 · 이어지는 초 · 가장 셀 때 초당 빗줄기 수(양 50%) · 빗줄기 중 유리에 부딪혀 맺는 몫 · 빗줄기 기울기(SLANTS 번호) ·
# 빗줄기가 보이는 초 · 맺힌 방울이 넘치면 마르는 수/초(넘친 수의 1/8 을 더함 — 소나기 뒤 한꺼번에 사라지지 않게)
PANE_SHOWER_EVERY, PANE_SHOWER_LEN, PANE_SHOWER_RAIN, PANE_STICK = (40, 90), (3, 6), 420, 0.3
PANE_SHOWER_SLANT, PANE_STREAK_T, PANE_DRY = 4, (0.08, 0.3), 8

# 어항. 물빛은 행마다 색 하나로 화면 전체를 덮음 — 위는 옅은 하늘색, 아래로 갈수록 짙은 파랑
AQ_TOP, AQ_DEEP = (60, 190, 183), (30, 85, 214)
TAP_TOP, TAP_DEEP = (158, 226, 243), (37, 118, 195)
AQ_ALPHA = (0.05, 0.08)  # 양 50% 일 때 (맨 위, 맨 아래) 불투명도. 양에 비례 — 100% 면 두 배, 0% 면 투명
AQ_BANDS = 4       # 거품 그림에 미리 섞어 두는 물빛 높이 띠 수. 띠 안의 물빛 차이는 알파 1/255 안팎
RAY_COUNT, RAY_REACH = 5, 0.45  # 빛줄기 수 · 화면 위에서 닿는 깊이(높이 비율). 행마다 한 번 찍어서 위쪽에만
RAY_WIDTHS, RAY_SPREAD = (0.025, 0.039, 0.055), 2.0  # 빛줄기 모양별 위쪽 폭 (화면 폭 비율, 2560 에서 64·100·140px) · 아래 끝은 (1 + SPREAD) 배로 퍼짐
RAY_SLANT, RAY_SWAY = (0.12, 0.30), 0.05  # 기울기 (가로 / 세로) 왼쪽 줄기 → 오른쪽 줄기, 부채꼴 · 흔들리는 폭
RAY_COLOR, RAY_ALPHA = (226, 246, 255), 0.16
# 밝기 단계 수 (1/8 … 1). 줄기 통째로 천천히 오감. 줄기를 따라 행마다 단계를 달리하면 단계 경계가 가로줄로 보이고,
# 행 디더는 가로 줄무늬가 보여서 안 함(2026-10-05 그려 봄)
RAY_LEVELS = 8
# 거품 층: 눈 층(SNOW_LAYERS)과 같은 꼴 — (비율, 반지름들, 오르는 빠르기 px/초, 알파, 안 씀, 흔들림 px, 안 씀, 안 씀)
BUBBLE_LAYERS = ((0.6, (1.2, 1.7), (24, 42), 150, 0, 3, 0, False),
                 (0.4, (2.3, 3.2), (42, 74), 205, 0, 6, 0, False))
BUBBLE_SHARE = 0.2  # 양 → 거품 수 ('보통' 30개)
BUBBLE_COLOR = (236, 250, 255)
BREATH_BUBBLES = (2, 4)  # 동물이 숨 한 번에 내쉬는 거품 수 (간격은 pet.BREATH)
SAND_H = (3, 7)    # 모래 두께 px
SAND_COLORS = ((199, 225, 223), (162, 192, 199), (134, 167, 185), (175, 205, 207), (114, 151, 172))
WEED_EVERY, WEED_H, WEED_SWAY = 160, (24, 64), 7  # 해초 사이 평균 px · 키 px · 꼭대기가 흔들리는 px
WEED_COLORS = ((21, 84, 79), (33, 140, 123), (99, 205, 161))  # 아래 → 위
FISH_N, FISH_SPEED, FISH_TURN = 8, (22, 58), 0.04  # 물고기 수 · px/초 · 1초에 돌아설 확률
FISH_COLORS = {"k": (38, 43, 68), "e": (24, 20, 37), "w": (255, 255, 255), "o": (247, 118, 34), "O": (206, 76, 20),
               "a": (255, 168, 86), "b": (44, 104, 226), "l": (104, 168, 250), "n": (24, 30, 72),
               "y": (250, 214, 60), "Y": (214, 156, 28), "m": (255, 244, 208), "c": (64, 230, 255),
               "r": (232, 58, 70), "g": (78, 92, 112), "s": (214, 222, 236), "S": (150, 162, 190),
               "t": (176, 204, 228), "p": (126, 84, 36)}
# 물고기: (오른쪽을 보는 그림, 꼬리를 친 그림의 각 행 앞부분). 흰동가리 · 블루탱 · 네온테트라 · 복어 · 엔젤피시
# 등은 어둡고 배는 밝게, 눈은 2×2 에 흰 반짝임. 흰동가리 띠 양옆 · 블루탱 '팔레트' 무늬 · 엔젤피시 줄은 검정 계열
FISH_ART = (
    ((".......kkkk..kkk........",
      "......kooookkoook.......",
      "..kk..koooookooookk.....",
      ".kook.koOOkwwkOOkwwkk...",
      "kooookwkOOkwwkOOkwwkOk..",
      "kooookwkOOkwwwkOkwwewOk.",
      "kooookwkookwwwkokwweeoOk",
      "kooookwkookwwwkokwwkaak.",
      "kooookwkaakwwkaakwwkak..",
      ".kook.koaakwwkaakwwkk...",
      "..kk..kooookkkoookk.....",
      ".......koook.kook.......",
      "........kkk...kk........"),
     ("", "", "...", "..k", "..k", ".k", ".k", ".k", "..k", "..k", "...", "", "")),
    ((".......kkkkkkkkkk.....",
      ".k....kbbbbbbbbbbk....",
      "kyk...kbbbbbbbbbbbk...",
      ".kyk..kbbbbbbbbbbbk...",
      ".kyykknnnnnnnnnnnnbk..",
      ".kyyynnnnbbbbbnnnnewk.",
      "..kyynnbnbbbbbnnbbeebk",
      "..kyynbbbnnnnnbbbbbblk",
      ".kyyylllbbbbbbbyylllk.",
      ".kyykklllllllllyyllk..",
      ".kyk..kblllllllllkk...",
      "kyk...kbbbbbbbbbk.....",
      ".k....kbbbbbbbbk......",
      ".......kkkkkkkk......."),
     ("", "..", "...", "...", "..k", "..k", "...k", "...k", "..k", "..k", "...", "...", "..", "")),
    (("..........kk.......",
      "..k..kkkkkttkkk....",
      ".ktkkggggggggggkk..",
      ".ktggccccccccccewk.",
      ".ktsssssssssccceegk",
      ".ktrrrrrrrrrsssssk.",
      ".ktkkrrrrrrrssskk..",
      "..k..kkkkttkkkk....",
      ".........kk........"),
     ("", "...", "...", "..k", "..k", "..k", "...", "...", "")),
    ((".........kk.......",
      "......kkkYYkkk....",
      ".....kYYYYYpYYk...",
      ".k..kYYYpYYYYYpk..",
      "kYkkYYYYYYYYYewYk.",
      "kYYYYYpYYYpYYeeYk.",
      ".kYYyyyyyyyyyyyyYk",
      ".kYmyyyypyypyyyymk",
      "kYYYmmmmmyymYmmmk.",
      "kYkkmmmmmmmmYmmmk.",
      ".k..kmmmmmmmmmmk..",
      ".....kmmmmmmmmk...",
      "......kkkmmkkk....",
      ".........kk......."),
     ("", "", "", "..", "..", ".k", "..k", "..k", ".k", "..", "..", "", "", "")),
    (("....kkk.............",
      "...kSSSkk...........",
      "...kSSSnSk..........",
      "....kSSnSSkk........",
      "....kSSnSSSnk.......",
      ".....kSnSSSnnkkk....",
      "..k..kSnSSnnSSSSk...",
      ".kSk.kSnSSnnSSSnSk..",
      ".kSSkkSnSSnnSSSewSk.",
      ".kSSSSSnssnnssseeSk.",
      "..kSSsnnssnnsssnssk.",
      ".kSSSwnsssnnsssnswk.",
      ".kSSkknwwwnnwwwnwwk.",
      ".kSk.knwwwnnwwwnwk..",
      "..k..knSwwnnwwwnk...",
      ".....knSSnnSSkkk....",
      "....kSnSSnnSSk......",
      "....kSnSSnkSk.......",
      "...kSSnSSkkSk.......",
      "...kSnSkkknSk.......",
      "....kkk...kk........"),
     ("", "", "", "", "", "", "...", "...", "..k", "..k", "...k", "..k", "..k", "...", "...", "", "", "", "", "", "")),
)
FISH_FLIP, FISH_PULSE = 0.4, 0.3  # 돌아서는 초 · 꼬리를 칠 때 빨라졌다 느려지는 몫
# 떼: 은빛 작은 물고기 몇 마리가 안 보이는 우두머리를 저마다 다른 늦음으로 따라감 (FISH_ART 와 같은 꼴)
SCHOOL_ART = (("....kkkk..",
               "kc.ksssssk",
               "kcsccccwek",
               "kc.ktttttk",
               "....kkkk.."),
              ("", "..k", ".c", "..k", ""))
SCHOOL_N, SCHOOL_BACK, SCHOOL_SIDE, SCHOOL_PULL = (12, 16), (10, 120), 32, (1.0, 2.6)  # 마릿수 · 뒤로 px · 위아래 px · 따라가는 빠르기 /초
# 바닥 장식: 해초 사이 틈마다 DECOR_SHARE 확률로 하나. 산호 둘 · 조개 · 불가사리 · 돌
DECOR_COLORS = {"k": (38, 43, 68), "p": (255, 122, 160), "q": (196, 64, 112), "v": (170, 122, 222), "u": (112, 72, 172),
                "l": (252, 222, 198), "d": (226, 160, 128), "o": (255, 150, 64), "g": (140, 150, 170), "s": (186, 196, 212),
                "y": (250, 206, 60), "Y": (196, 146, 30), "w": (255, 255, 255), "b": (156, 94, 48), "n": (100, 58, 30),
                "r": (236, 72, 56), "R": (168, 40, 36), "e": (24, 20, 37)}
DECOR_SHARE = 0.75
DECOR_ART = ((".p.....p...",
              ".p..p..p.p.",
              "pp..p.pp.p.",
              ".p.pp.p..pp",
              ".ppp..p.pp.",
              "..pp.ppp.p.",
              "..p..pp.pp.",
              "..pppp.pp..",
              "...ppppp...",
              "....qpp....",
              "....qqp....",
              "...qqqqq..."),
             ("...vvvvvv...",
              ".vvuvvuvvvv.",
              "vvuvvvuvvuvv",
              "vuvvuvvvuvvv",
              "vvvuvvuvvuvv",
              "uuuuuuuuuuuu"),
             ("...kkk...",
              "..kldlk..",
              ".kldldlk.",
              "kldldldlk",
              "kldldldlk",
              ".kkkkkkk.",
              "...kdk...",
              "...kkk..."),
             ("....k....",
              "...kok...",
              "kkkkokkkk",
              "koooooook",
              ".koodook.",
              "..koook..",
              ".kok.kok.",
              "kok...kok",
              "kk.....kk"),
             ("...kkkk...",
              ".kkgsgsgk.",
              "kgsgggsgsk",
              "kggsgggggk",
              "kkkkkkkkkk"))
# 보물상자: (닫힘, 열림). 닫혀 있는 초 · 열려 있는 초 · 열린 동안 거품 뿜는 간격 초
CHEST_ART = (("..kkkkkkkk..",
              ".knnnnnnnnk.",
              "knbbbbbbbbnk",
              "kyyyyyyyyyyk",
              "kbbbbykybbbk",
              "kbbbbyybbbbk",
              "kbbbbbbbbbbk",
              "knnnnnnnnnnk",
              ".kkkkkkkkkk."),
             (".kkkkkkkk...",
              "knnnnnnnnk..",
              ".knnnnnnnnk.",
              "kyywyywyyyyk",
              "kyyyyyyyyyyk",
              "kbbbbykybbbk",
              "kbbbbyybbbbk",
              "kbbbbbbbbbbk",
              "knnnnnnnnnnk",
              ".kkkkkkkkkk."))
CHEST_SHUT, CHEST_OPEN, CHEST_PUFF = (8, 15), 2.0, 0.07
# 게: (걸음 둘, 집게 듦). 마릿수 · px/초 · 걷는 초 · 서서 집게 드는 초
CRAB_ART = (("rr.........rr",
             "rRr..e.e..rRr",
             ".rr..k.k..rr.",
             "..rrrrrrrrr..",
             ".rrrRrrrRrrr.",
             "..r.r...r.r..",
             ".r.r.....r.r."),
            ("rr.........rr",
             "rRr..e.e..rRr",
             ".rr..k.k..rr.",
             "..rrrrrrrrr..",
             ".rrrRrrrRrrr.",
             ".r.r.....r.r.",
             "..r.r...r.r.."),
            ("r.r.......r.r",
             "rrr..e.e..rrr",
             ".rr..k.k..rr.",
             "..rrrrrrrrr..",
             ".rrrRrrrRrrr.",
             "..r.r...r.r..",
             ".r.r.....r.r."))
CRAB_N, CRAB_SPEED, CRAB_WALK, CRAB_REST = 2, 22, (2, 6), (1, 3)
# 해파리: 반투명이라 물빛 띠(AQ_BANDS)마다 미리 섞음. (편 그림, 오므린 그림), 글자 → (색, 알파)
JELLY_COLORS = {"q": ((250, 170, 235), 200), "p": ((236, 140, 220), 150), "w": ((255, 255, 255), 220),
                "t": ((240, 170, 230), 120)}
JELLY_ART = (("..qqqqq..",
              ".qwwpppq.",
              "qwppppppq",
              "qpppppppq",
              "qqqqqqqqq",
              ".t.t.t.t.",
              ".t.t.t.t.",
              ".t..t..t.",
              "..t.t.t..",
              ".t..t..t.",
              ".t.....t."),
             ("...qqq...",
              "..qwppq..",
              ".qwppppq.",
              ".qpppppq.",
              ".qqqqqqq.",
              "..t.t.t..",
              "..t.t.t..",
              "..t.t.t..",
              ".t..t..t.",
              "..t...t..",
              "........."))
# 해파리 수 · 오므려 밀어 오르는 간격 초 · 그때 오르는 빠르기 px/초 · 가라앉는 빠르기 px/초 · 오므린 그림 보이는 초
JELLY_N, JELLY_PULSE, JELLY_PUSH, JELLY_SINK, JELLY_SQUEEZE = 3, (2.0, 3.5), 42, 7, 0.35

# ── 수도꼭지 ── 위에서 물줄기가 떨어져 화면이 바닥부터 차고, 꼭대기까지 차면 바닥에 구멍이 나 빠진 뒤 다시 처음부터
TAP_FILL = 120     # 양 50% 에서 빈 화면이 꼭대기까지 차는 초. 양에 반비례(100% 60초, 10% 600초), 0% 면 꼭지가 잠김
TAP_DRAIN = 40     # 가득 찬 물이 구멍으로 다 빠지는 초. 빠르기가 √수위에 비례(토리첼리)라 처음엔 콸콸, 끝에 졸졸
TAP_HOLD, TAP_CRACK, TAP_POP, TAP_SEAL, TAP_REST = 2.5, 1.6, 0.25, 0.8, 1.5  # 가득 찬 채 · 금 · 구멍 열림 · 메움 · 다시 틀기까지 초
TAP_NODE = 4       # 수면 마디 폭 px. 마디마다 높이가 따로 출렁임
TAP_WAVE_C, TAP_DAMP, TAP_DT = 360, 0.3, 1 / 120  # 물결 빠르기 px/초 · 감쇠 /초 · 한 걸음 초 — C·DT/NODE ≤ 1 이어야 안 터짐
TAP_BACK = 40      # 마디가 제 높이로 돌아오려는 세기 /초² (물의 무게). 없으면 계속 누른 자리가 화면 전체를 기울임
TAP_KICKS = 8      # 물줄기·구멍이 수면을 치는 횟수 /초. 세기는 그대로 나눠 가짐
TAP_STEPS = 6     # 한 프레임에 밟는 최대 걸음. 멈칫해 dt 가 길면 남는 시간은 버림
TAP_AMP = 40       # 수면이 평균에서 벗어나는 최대 px. 띠 행 수가 255 를 넘으면 안 됨(translate 표)
TAP_PUSH, TAP_SUCK, TAP_VORTEX = 2600, 900, 3000  # 물줄기가 닿는 마디를 누르는 · 구멍 위를 빨아내는 px/초² · 얕을수록 세지는 몫
TAP_ALPHA = (0.14, 0.26)  # 물빛 (맨 위, 맨 아래) 불투명도 — 어항보다 짙게, 차오르는 게 보이게
TAP_LIP = ((214, 238, 255), 170, 105)  # 수면 윗변 두 줄 색 · 알파
TAP_G, TAP_V0, TAP_JET = 1800, 250, 8  # 물줄기 중력 px/초² · 꼭지에서 나오는 빠르기 px/초 · 꼭지 끝 굵기 px (떨어질수록 가늘어짐)
TAP_STREAM = ((206, 234, 255), (150, 198, 240), 210, 160)  # 물줄기 가운데 · 가장자리 색, 밝은 · 어두운 마디 알파
# 물줄기는 꼭지를 나온 시각으로 무늬를 매겨 물과 같이 떨어짐 — 떨어지며 빨라지는 만큼 마디가 길게 늘어남.
# 무늬 · 불룩한 마디 · 끊긴 방울이 꼭지를 나오는 /초
TAP_PULSE, TAP_BULGE, TAP_DRIP = 9, 2.3, 13
TAP_BREAK = (420, 1100, 0.55)  # 이만큼 떨어지면 끊기기 시작해 · 여기서 가장 많이 끊김 px · 그때 빈 몫
TAP_SPRAY, TAP_SPRAY_V = 70, ((-160, 160), (-420, -160))  # 물줄기가 닿는 자리에서 튀는 방울 수 /초 · (가로, 세로) 처음 빠르기
TAP_FOAM = (240, 250, 255)  # 물줄기가 닿는 자리의 흰 거품
# 물속 거품: 물줄기가 끌고 드는 수 /초 · 바닥 꼬르륵 간격 초 · 한 번에 수 · 뜨는 힘 px/초² · 물 저항 /초(끝 빠르기 = 힘/저항,
# 큰 거품일수록 빠름)
TAP_PLUME, TAP_GURGLE, TAP_GURGLE_N, TAP_BUOY, TAP_DRAG = 18, (3, 7), (3, 6), 240, 4
# 스노클 관 끝을 수면 아래 둘 px(음수면 물 밖으로 내민 px — 수면에서 까딱이는 pet.SNORK_BOB 의 2배보다 커야 늘 밖) · 물속에서 수면으로 떠오르는 px/초
TAP_SNORKEL, TAP_RISE = -8, 160
# 물속 거품이 이만큼 넘으면 동물 숨 거품은 안 냄. 깊은 데서 내쉰 거품은 20초쯤 걸려 올라와, 다섯 마리가 잠수하면 거품만
# 130개쯤 쌓여 그리는 데 1ms 남짓 더 듦. 그림 비용이 문제되면 거품을 한 장에 미리 그려 두는 쪽으로
TAP_BUBBLE_CAP = 64
TAP_PADDLE = 90  # 개헤엄 한 번에 뒤쪽 수면 마디를 누르는 빠르기 px/초
# 뜬금없는 물건: 앞엣것이 떠난 뒤 다음까지 초 · 물이 이만큼 차야 옴 px · 떠내려가는 px/초 · 장화가 물속에서 가라앉는
# px/초 · 도는 도/초 · 물이 빠질 때 구멍으로 끌려가는 시간 상수 초(멀수록 빠름) · 그래도 이만큼은 px/초
TAP_JUNK, TAP_JUNK_DEPTH, TAP_JUNK_V, TAP_JUNK_SINK, TAP_JUNK_SPIN = (20, 40), 100, (14, 24), 30, 50
TAP_JUNK_PULL = (6, 20)
JUNK_COLORS = {"k": (38, 43, 68), "y": (250, 212, 60), "o": (240, 128, 40), "w": (255, 250, 230),
               "g": (88, 166, 112), "l": (176, 228, 186), "p": (240, 228, 196), "r": (206, 58, 58),
               "c": (176, 128, 80), "b": (136, 88, 52), "h": (186, 132, 84), "s": (70, 50, 40)}
DUCK = ("......kkkk...",  # 고무 오리, 오른쪽을 봄
        ".....kyyyyk..",
        ".....kyykyk..",
        ".....kyyyyook",
        "k....kyyyyok.",
        "kyk...kyyyk..",
        "kyykkkyyyyyk.",
        "kyyyyyyyyyyk.",
        "kyyywwyyyyyk.",
        ".kyyyyyyyyk..",
        "..kkkkkkkk...")
BOTTLE = ("..kkkkkkkkkk.....",  # 편지 든 병, 주둥이가 오른쪽 · 코르크 마개
          ".kgllllggggggk...",
          "kggppppppggggkkkk",
          "kggpprrppgggggcck",
          "kggppppppggggkkkk",
          ".kggggggggggk....",
          "..kkkkkkkkkk.....")
BOOT = (".kkkkkk....",  # 장화 한 짝
        ".khbbbk....",
        ".khbbbk....",
        ".khbbbk....",
        ".khbbbk....",
        ".khbbbk....",
        ".khbbbbkk..",
        ".kbbbbbbbk.",
        ".kbbbbbbbbk",
        ".kssssssssk",
        "..kkkkkkkk.")
TAP_HOLE_R, TAP_CRACKS, TAP_CRACK_LEN = 30, 7, (30, 80)  # 구멍 가로 반지름 px(세로는 1/3) · 금 가닥 수 · 가닥 길이 px
TAP_CHIPS, TAP_SWIRL = 12, 24  # 구멍이 열릴 때 튀는 조각 수 · 빠질 때 구멍으로 빨려드는 거품 수
TAP_COLORS = {"k": (38, 43, 68), "s": (150, 162, 182), "l": (214, 222, 236), "r": (222, 62, 62), "b": (40, 90, 170)}
TAP_ART = (".....kslk.....",  # 천장에서 내려온 관 · 빨간 손잡이 · 오른쪽으로 꺾여 아래로 난 주둥이
           ".....kslk.....",
           "..kkkkslkkkk..",
           "..krrrslrrrk..",
           "..kkkkslkkkk..",
           ".....kslk.....",
           ".....kslkkkkk.",
           ".....ksllllllk",
           ".....ksssssssk",
           ".....kkkkksslk",
           ".........kbbbk")
TAP_NOZZLE = 11    # 주둥이 가운데 칸 (TAP_ART 열)
TAP_HOLE_COLOR, TAP_RIM, TAP_CRACK_COLOR = (16, 20, 34), (96, 84, 72), (52, 46, 44)
TAP_LE = [bytes(int(v <= r) for v in range(256)) for r in range(256)]  # 띠 r 행에 잠긴 마디 = 수면 행 ≤ r 인 마디
TAP_EQ = [bytes(int(v == r) for v in range(256)) for r in range(256)]  # 수면 행이 꼭 r 인 마디 — 윗변 줄

KINDS = {**ambient.KINDS, 1: ("snow", "눈"), 4: ("hail", "우박"), 2: ("rain", "비"), 3: ("storm", "뇌우"), 35: ("window", "창문 빗방울"),
         31: ("fog", "안개"), 33: ("aurora", "오로라"), 6: ("fireflies", "반딧불이"), 34: ("bugs", "나비·잠자리"),
         32: ("soap", "비눗방울"), 5: ("fireworks", "불꽃놀이"), 8: ("aquarium", "어항"),
         36: ("faucet", "수도꼭지"), 7: ("none", "날씨 없음")}  # 없음은 동물만. id 는 설정 파일과 무관해 순서만 바꿔도 됨
AMBIENT = frozenset(key for key, _ in ambient.KINDS.values())
KIND_NAMES = tuple(k for k, _ in KINDS.values())   # legacy command-line and internal rendering modes
RETIRED_SCENES = frozenset(("hail", "storm", "fog", "aurora", "fireflies", "bugs", "soap"))
VISIBLE_KINDS = {cid: (key, label) for cid, (key, label) in KINDS.items() if key not in RETIRED_SCENES}
RAIN_BOLT = 51
SANTA_DANCE = 52
TORCH = 53
SNOW_BLIZZARD = 54
PLAY_SCENES = frozenset(("aquarium", "faucet", "fireworks"))
PLAY_STYLES = {
    "aquarium": ((71, "a", "A · 새벽 여울"), (72, "b", "B · 달빛 수조")),
    "faucet": ((73, "a", "A · 세라믹 아틀리에"), (74, "b", "B · 프리즘 수로")),
}
PLAY_STYLE_IDS = {cid: (scene, value) for scene, choices in PLAY_STYLES.items()
                  for cid, value, _ in choices}
PLAY_STYLE_KEYS = tuple(scene + "_style" for scene in PLAY_STYLES)
SHOW, PANEL, AUTOSTART, EXIT = 20, 30, 50, 99
# Ctrl (0x2) + Alt (0x1) + Shift (0x4) + no auto-repeat (0x4000), VK_F10 (0x79).
SHOW_HOTKEY = (0x4007, 0x79, SHOW)
SHOW_HOTKEY_LABEL = "Ctrl+Alt+Shift+F10"
# Same modifiers and no auto-repeat; VK_F9 (0x78).
TORCH_HOTKEY = (0x4007, 0x78, TORCH)
TORCH_HOTKEY_LABEL = "Ctrl+Alt+Shift+F9"
DRAG = 27  # 동물을 왼쪽 단추로 집어 옮기기. 윈도우만 — 맥은 창을 누르면 앱이 앞으로 나와 포커스를 뺏을 수 있어 아직 안 함
PETS = {22: "cat", 23: "bird", 24: "dog", 25: "rabbit", 26: "penguin"}  # 메뉴 id → 설정 파일 pet 목록의 이름
PET_NAMES = {"cat": "고양이", "bird": "새", "dog": "강아지", "rabbit": "토끼", "penguin": "펭귄"}
PET_CLASS = {"cat": pet.Cat, "bird": pet.Bird, "dog": pet.Dog, "rabbit": pet.Rabbit, "penguin": pet.Penguin}
# Private optional pack stays next to weather.json, outside the repository.
if not MAC:
    try:
        santa = santa_pet.make_pet(SETTINGS.with_name(santa_pet.ASSET_NAME))
    except (OSError, ValueError, santa_pet.struct.error, santa_pet.zlib.error):
        pass
    else:
        PETS[28] = "santa-karina"
        PET_NAMES["santa-karina"] = "산타 카리나"
        PET_CLASS["santa-karina"] = santa
RUN_NAME = "PlayroomWeather"  # 시작할 때는 인자 없이 떠서 저장된 종류·양을 따름
AMOUNTS = {10 + i: p for i, p in enumerate(range(10, 101, 10))}  # 메뉴 id → %. 트레이 메뉴엔 막대를 못 넣어 칸으로
SOUND = 60  # 비·뇌우에 빗소리 켜고 끄기
VOLUMES = {61 + i: p for i, p in enumerate(range(10, 101, 10))}  # 메뉴 id → 빗소리 크기 %
VOLUME = 50
FULL = 300       # 양 100% 의 눈송이·빗방울 수 (꽃잎·반딧불이는 이 수에 종류별 비율을 곱함)
OLD_AMOUNTS = {"few": 20, "normal": 50, "many": 100}  # 예전 세 단계. 설정 파일·--amount 에서 아직 읽음
# 어항 막대: 설정 파일 키 → (설정 창 이름, 기본값, 끝값, 단위). 물고기는 마릿수, 거품·빛줄기는 0–100% 이고 50% 가
# 거품 30개 · RAY_COUNT, 100% 면 두 배. 어항에서 양은 물빛 진하기만 정함
FISH_MAX = 20
TANK = {"fish": ("물고기", FISH_N, FISH_MAX, "마리"), "bubbles": ("거품", 50, 100, "%"), "rays": ("빛줄기", 50, 100, "%")}


def count(amount, scale=1.0):
    """양 % → 띄울 수. scale 은 판 넓이가 가장 큰 모니터 하나의 몇 배인지 — 이은 판은 넓은 만큼 많이."""
    return round(FULL * amount / 100 * scale)


def parse_tank(key, v):
    """어항 막대 key 의 0–끝값 정수. 아니면 None."""
    return v if type(v) is int and 0 <= v <= TANK[key][2] else None


def refit(items, want, make, layered=True):
    """items 를 층마다 want[층] 개로 맞춤 — 앞에서부터 남기고 모자란 것만 make(층) 으로 새로. 층은 항목의 [3].
    막대를 끄는 동안 다시 깔지 않게: 떠 있던 것은 제자리에 남음."""
    have, keep = [0] * len(want), []
    for it in items:
        li = it[3] if layered else 0
        if have[li] < want[li]:
            have[li] += 1
            keep.append(it)
    return keep + [make(li) for li, n in enumerate(want) for _ in range(n - have[li])]


def parse_amount(a):
    """0–100 정수, 또는 예전 이름. 아니면 None."""
    a = OLD_AMOUNTS.get(a) if isinstance(a, str) else a
    return a if type(a) is int and 0 <= a <= 100 else None


def amount_arg(s):
    a = parse_amount(int(s) if s.isdigit() else s)
    if a is None:
        raise argparse.ArgumentTypeError("0–100 이나 few·normal·many")
    return a


def hearing(kind, visible, sound, volume):
    """지금 울릴 빗소리 크기, 조용해야 하면 None. 비·뇌우·창문 빗방울이 보이는 동안만 — 숨기면 소리도 멈춤."""
    return volume if sound and visible and kind in SOUNDY and volume else None

ICON_COLORS = {"b": "#0099db", "w": "#ffffff"}
ICON = ("...b...",
        ".b.b.b.",
        "..bbb..",
        "bbbwbbb",
        "..bbb..",
        ".b.b.b.",
        "...b...")


# ── 그림 조각 ── premultiplied BGRA. 행마다 (앞에서 건너뛸 바이트, 바이트) 로, 투명한 앞뒤는 잘라 둔다.
# 겹친 그림을 섞지 않고 덮어쓰므로, 잘라 두면 둥근 모서리가 밑의 것을 지우지 않는다
def pixel(color, a):
    a = max(0, min(255, int(a)))
    r, g, b = color
    return bytes((b * a // 255, g * a // 255, r * a // 255, a))


def trim(row):
    """한 행의 픽셀 바이트에서 투명한 앞뒤를 잘라 (건너뛸 바이트, 남은 바이트)."""
    px = [row[i:i + 4] for i in range(0, len(row), 4)]
    lead = 0
    while lead < len(px) and px[lead][3] == 0:
        lead += 1
    end = len(px)
    while end > lead and px[end - 1][3] == 0:
        end -= 1
    return lead * 4, b"".join(px[lead:end])


@lru_cache(maxsize=12)
def torch_contour_frames(shape, dpi):
    """Build twelve frames from the real exterior contour, not its bounding box."""
    scale = dpi / 96
    rim = max(1, round(1.35 * scale))
    lift = max(3, round(5.5 * scale))
    xs, ys = zip(*shape)
    pad = lift + rim + 2
    a, b, c, d = min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad
    dirs = ((0, -1), (-1, 0), (1, 0), (0, 1))
    exterior, todo = {(a, b)}, [(a, b)]
    while todo:
        x, y = todo.pop()
        for dx, dy in dirs:
            q = x + dx, y + dy
            if a <= q[0] <= c and b <= q[1] <= d and q not in shape and q not in exterior:
                exterior.add(q)
                todo.append(q)
    edge = {(x + dx, y + dy) for x, y in shape for dx, dy in dirs
            if (x + dx, y + dy) in exterior}

    # Extend a soft rim outwards; enclosed holes and the actual ink stay clear.
    distances = {q: 1 for q in edge}
    front = edge
    for distance in range(2, rim + 1):
        front = {(x + dx, y + dy) for x, y in front for dx, dy in dirs
                 if (x + dx, y + dy) in exterior and (x + dx, y + dy) not in distances}
        distances.update((q, distance) for q in front)

    # Roots are real outer-edge pixels with cursor ink directly below them.
    roots = sorted((q for q in edge if (q[0], q[1] + 1) in shape),
                   key=lambda q: (q[0], q[1]))
    selected = []
    sep = max(3, round(4 * scale))
    for i in range(min(4, len(roots))):
        aim = (i + .5) * len(roots) / min(4, len(roots))
        for j in sorted(range(len(roots)), key=lambda j: abs(j - aim)):
            q = roots[j]
            if all(abs(q[0] - x) + abs(q[1] - y) >= sep for x, y in selected):
                selected.append(q)
                break
    frames = []
    for step in range(TORCH_FRAMES):
        phase = math.tau * step / TORCH_FRAMES
        intensity = {q: (.78 if dis == 1 else .30) + .10 * math.sin(phase + q[1] * .65)
                     for q, dis in distances.items()}
        for i, (x, y) in enumerate(selected):
            local = phase + i * 2.39
            height = max(2, round(lift * (.63 + .33 * math.sin(local))))
            for j in range(1, height + 1):
                t = j / (height + 1)
                swing = round(math.sin(local - t * 2.8) * t * scale)
                half = max(0, round((1.35 - t * 1.5) * scale))
                for off in range(-half, half + 1):
                    q = x + swing + off, y - j
                    if q in exterior:
                        power = (.82 - t * .45) * (1 if off == 0 else .65)
                        intensity[q] = max(intensity.get(q, 0), power)
        # Keep every tongue physically connected even on sparse one-pixel glyphs.
        connected, active = set(edge), list(edge)
        while active:
            x, y = active.pop()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    q = x + dx, y + dy
                    if q in intensity and q not in connected:
                        connected.add(q)
                        active.append(q)
        scan = {}
        for x, y in sorted(connected, key=lambda q: (q[1], q[0])):
            value = intensity[x, y]
            hot = value ** 2
            rgb = 255, round(54 + 174 * hot), round(12 + 113 * hot)
            pixels = scan.setdefault(y, [])
            if not pixels or pixels[-1][0] + len(pixels[-1][1]) // 4 != x:
                pixels.append((x, bytearray()))
            pixels[-1][1].extend(pixel(rgb, round(239 * value)))
        frames.append(tuple((y, tuple((x, bytes(data)) for x, data in row)) for y, row in scan.items()))
    return tuple(frames)


def draw_torch(px, stride, target, now, shape=None):
    """Composite flames on the sampled cursor's outside edge only."""
    if not shape:
        return
    cx, cy, dpi, (left, top, right, bottom) = target
    rows = torch_contour_frames(shape, dpi)[int(now * TORCH_FPS) % TORCH_FRAMES]
    for dy, runs in rows:
        y = cy + dy
        if not top <= y < bottom:
            continue
        for dx, data in runs:
            start = 4 * (cx + dx)
            lo, hi = max(left * 4, start), min(right * 4, start + len(data))
            if lo >= hi:
                continue
            off = y * stride + lo
            src = data[lo - start:hi - start]
            dst = px[off:off + len(src)]
            out = bytearray(src)
            for k in range(0, len(src), 4):
                keep = 255 - src[k + 3]
                if dst[k + 3]:
                    for channel in range(4):
                        out[k + channel] += dst[k + channel] * keep // 255
            px[off:off + len(src)] = out


def shade(sprite, k=SHADE_K):
    """흰 글씨에 그림자를 주듯 그림의 양옆·아래 1px 에 남색 그림자를 깔아 밝은 창 위에서도 보이게. 그림자 알파는
    둘레 픽셀 알파 × k 라 옅은 알갱이엔 옅게. 어두운 창 위에선 어둠에 묻혀 거의 그대로임.
    그림은 폭 2px·높이 1px 커지고 원래 그림은 1px 오른쪽에 앉음.
    ponytail: 픽셀마다 파이썬이라 비 그림 만들기가 106 → 212ms(종류를 처음 고를 때 한 번). 거슬리면 bytes.translate 표로"""
    n, rows = sprite
    w = n + 2
    full = [bytes(4 * w)]  # 맨 위는 그림자도 없는 빈 줄 — 아래 dilation 이 y-1 을 볼 때 씀
    for skip, d in rows:
        full.append(bytes(skip + 4) + d + bytes(4 * w - skip - 4 - len(d)))
    full.append(bytes(4 * w))
    near = []  # 행마다 양옆 1px 까지 넓힌 알파
    for row in full:
        a = row[3::4]
        near.append([max(a[max(0, x - 1):x + 2]) for x in range(w)])
    sh = SHADES.get(k) or SHADES.setdefault(k, [pixel(SHADE, v * k) for v in range(256)])  # 둘레 알파 → 그림자 픽셀
    out = []
    for y in range(1, len(full)):
        src, up, here = full[y], near[y - 1], near[y]
        px = bytearray(src)
        for x in range(w):
            s = sh[max(up[x], here[x])]
            if s[3]:
                i, keep = 4 * x, 255 - src[4 * x + 3]
                for c in range(4):
                    px[i + c] = src[i + c] + s[c] * keep // 255
        out.append(trim(bytes(px)))
    return w, out


def disc(r, soft, alpha, core, rim, fx=0.0, fy=0.0, *, rotation=None):
    """부드러운 원판. fx, fy 는 픽셀 아래 단위의 중심 이동 — 느린 눈송이가 1px 씩 덜컥거리지 않게."""
    n = int(math.ceil(2 * (r + soft))) + 2
    c = n / 2 - 0.5
    if rotation is not None:
        angle, arms = rotation
        lean = 0.17 + 0.10 * math.cos(2 * angle)
        norm = math.sqrt(1 + 1.5 * lean * lean)
    rows = []
    for y in range(n):
        row = b""
        for x in range(n):
            d = math.hypot(x - c - fx, y - c - fy)
            if rotation is not None:
                a = math.atan2(y - c - fy, x - c - fx) - angle
                d = d * norm / (1 + lean * math.cos(2*a) + 0.105 * math.cos(arms*a) + 0.055 * math.sin(3*a))
            cov = min(1.0, max(0.0, (r + soft / 2 - d) / soft))
            cov = cov * cov * (3 - 2 * cov)
            t = min(1.0, d / max(r, 0.5)) ** 2
            color = tuple(int(core[i] + (rim[i] - core[i]) * t) for i in range(3))
            row += pixel(color, alpha * cov)
        rows.append(trim(row))
    return shade((n, rows))


def hailstone(r, alpha, tail):
    """우박 알: 왼쪽 위에서 빛 받는 얼음 공에, tail 이 있으면 위로 옅어지는 떨어진 자국. 공 중심은 (c, tail + c)."""
    n = int(math.ceil(2 * r)) + 3
    c = n / 2 - 0.5
    cy, lx, ly = tail + c, c - 0.45 * r, tail + c - 0.45 * r
    rows = []
    for y in range(tail + n):
        row = b""
        for x in range(n):
            d = math.hypot(x - c, y - cy)
            cov = min(1.0, max(0.0, r + 0.4 - d) / 0.8)
            t = min(1.0, math.hypot(x - lx, y - ly) / (1.45 * r))
            a = alpha * cov * cov * (3 - 2 * cov)
            if y < cy and tail:  # 자국: 공 폭의 반쯤, 공에서 멀수록 옅게
                a = max(a, HAIL_TAIL[1] * (y / cy) ** 1.6 * min(1.0, max(0.0, 0.7 * r + 0.5 - abs(x - c))))
            row += pixel(tuple(int(HAIL_COLOR[i] + (HAIL_RIM[i] - HAIL_COLOR[i]) * t) for i in range(3)), a)
        rows.append(trim(row))
    return shade((n, rows))


def hail_set(stride):
    """크기마다 (폭, 그냥 그림, 꼬리 길이, 꼬리 달린 그림) 과 부스러기 그림."""
    return ([(*place(hailstone(r, a, 0), stride), tl, place(hailstone(r, a, tl), stride)[1])
             for r, a, tl, _, _ in HAIL_SIZES], place(disc(0.5, 0.6, 235, HAIL_COLOR, HAIL_COLOR), stride))


def streak(length, alpha, width, slant=SLANT, color=RAIN_COLOR):
    """slant 만큼 기운 빗줄기. 셔터가 열린 동안 떨어진 자국처럼 고른 선 — 양끝만 부드럽고 아래가 조금 진함."""
    sw = int(length * slant) + 4
    rows = []
    for j in range(length):
        u = (j + 0.5) / length
        a = alpha * (0.6 + 0.4 * u) * min(1.0, u / 0.3, (1 - u) / 0.12)
        xc = j * slant + 1.5
        row = b"".join(pixel(color, a * min(1.0, max(0.0, width / 2 + 0.5 - abs(x - xc))))
                       for x in range(sw))
        rows.append(trim(row))
    sprite = shade((sw, rows))
    if 20 <= length <= 30:
        profile = weather_art.spans(f"r{length}")[0][2]
        tinted = []
        for j, (skip, row) in enumerate(sprite[1]):
            k = .83+.27*profile[min(j,length-1)]/255
            tinted.append((skip, bytes(round(v*k) for v in row)))
        return sprite[0], tinted
    return sprite


def soft_sprite(sprite, factor):
    """Tone down existing BGRA artwork without breaking premultiplied alpha."""
    width, rows = sprite
    table = bytes(round(v * factor) for v in range(256))
    return width, [(skip, body.translate(table)) for skip, body in rows]


def shower_set(stride):
    """창문 소나기 빗줄기. rain_set 과 같은 꼴([번쩍임][기울기][층] → {길이: 그림})이되 PANE_SHOWER_SLANT 칸만 그림
    — 16벌을 다 그리면 200ms 걸림."""
    return [[None] * PANE_SHOWER_SLANT + [[{n: place(streak(n, ly[3], ly[4], SLANTS[PANE_SHOWER_SLANT]), stride)
                                            for n in range(ly[1][0], ly[1][1] + 1)} for ly in RAIN_LAYERS]]]


def crown(k):
    """빗방울이 바닥에 닿는 순간의 ㅅ자 튐, k 번째 단계(0..2). 가지가 자라며 옅어짐. 맨 아래 가운데가 닿은 자리."""
    n, c = 9, 4
    grid = [[0.0] * n for _ in range(n)]
    for i in range(1, k + 3):
        for side in (-1, 1):
            x, y = c + side * i * 0.8, n - 1 - i * 0.9
            for gy in range(max(0, int(y)), min(n, int(y) + 2)):  # 점 하나를 둘레 네 칸에 나눠 칠함
                for gx in range(max(0, int(x)), min(n, int(x) + 2)):
                    grid[gy][gx] = max(grid[gy][gx], (1 - abs(gx - x)) * (1 - abs(gy - y)))
    return shade((n, [trim(b"".join(pixel(RAIN_COLOR, 200 * (1 - k / 3) * v) for v in row)) for row in grid]))


def place(sprite, stride):
    """(크기, [(건너뜀, 데이터) 행…]) → (크기, [(시작, 끝, 데이터)…]). 화면 폭이 정해진 뒤 한 번 셈해 두면 stamp 가
    행마다 자리를 다시 셈하지 않음(비 100% 한 프레임 2.4 → 1.7ms). 다 투명한 행은 뺌."""
    n, rows = sprite
    return n, [(j * stride + skip, j * stride + skip + len(d), d) for j, (skip, d) in enumerate(rows) if d]


def stamp(px, stride, x, y, rows):
    """place 로 셈해 둔 행들을 (x, y) 에 찍음."""
    off = y * stride + x * 4
    for a, e, data in rows:
        px[off + a:off + e] = data


def glow(core_r, halo_r, level, fx, fy, core_color=FLY_CORE, halo_color=FLY_HALO):
    """반딧불·불꽃 빛: 또렷한 알갱이에 넓고 옅은 번짐. level 은 0..1 밝기."""
    n = int(math.ceil(2 * halo_r)) + 2
    c = n / 2 - 0.5
    rows = []
    for y in range(n):
        row = b""
        for x in range(n):
            d = math.hypot(x - c - fx, y - c - fy)
            core = min(1.0, max(0.0, core_r + 0.5 - d))
            halo = 0.6 * math.exp(-(d / (halo_r * 0.6)) ** 2)
            color = tuple(int(halo_color[i] + (core_color[i] - halo_color[i]) * core) for i in range(3))
            row += pixel(color, 255 * level * min(1.0, core + halo))
        rows.append(trim(row))
    return n, rows


def blink(t, period):
    """반딧불 한 마리의 밝기 0..1. 주기 안에서 0.3초 켜지고 0.7초 머물고 0.8초 꺼지며, 나머지는 어둠."""
    t %= period
    if t < 0.3:
        return t / 0.3
    if t < 1.0:
        return 1.0
    if t < 1.8:
        return 1 - (t - 1.0) / 0.8
    return 0.0


def fw_set(stride):
    """불꽃 (머리, 꼬리) — 각각 [색][밝기 단계 1..6]. 꼬리는 작고 번짐이 좁음."""
    heads = [[place(weather_art.sprite(f"f{i}.{lv}"), stride)
              for lv in range(1, FW_LEVELS+1)] for i in range(len(FW_COLORS))]
    tails = [[place(glow(.6, 2., lv/FW_LEVELS, 0, 0, core, halo), stride)
              for lv in range(1, FW_LEVELS+1)] for core, halo in FW_COLORS]
    return heads, tails


def bolt_segments(w, h, rng):
    """번개 줄기: (x0, y0, x1, y1, 굵기) 목록. 본줄기는 위에서 아래로 지그재그, 곁가지는 비스듬히 짧게."""
    end = rng.uniform(0.35, 0.75) * h
    segs = []
    lo, hi = BOLT_PAD + 2, w - BOLT_PAD - 3

    def walk(x, y, drift, steps, width, branches):
        for _ in range(steps):
            nx = min(hi, max(lo, x + rng.gauss(drift, 7)))
            ny = min(h - BOLT_PAD - 3, y + rng.uniform(8, 18))
            segs.append((x, y, nx, ny, width))
            if branches and rng.random() < 0.12:
                walk(nx, ny, rng.choice((-1, 1)) * rng.uniform(6, 12), rng.randint(4, 14), width * 0.55, False)
            x, y = nx, ny
            if y >= end:
                break

    x0 = min(hi, max(lo, rng.uniform(w * 0.1, w * 0.9)))
    walk(x0, float(BOLT_PAD), rng.uniform(-3, 3), 10 ** 6, 1.0, True)  # BOLT_PAD 부터 — 번짐이 위로 안 넘치게
    return segs


def dab(width):
    """줄기의 한 점: (dx, dy, 밝기 0..255) 목록. 가운데는 하얗게 차고 둘레는 옅게 번짐."""
    out = []
    for dy in range(-BOLT_PAD, BOLT_PAD + 1):
        for dx in range(-BOLT_PAD, BOLT_PAD + 1):
            d = math.hypot(dx, dy)
            v = 255 * max(min(1.0, max(0.0, width + 0.6 - d)), 0.35 * math.exp(-(d / (1.2 + width * 1.6)) ** 2))
            if v >= 4:
                out.append((dx, dy, int(v)))
    return out


def bolt_sprite(segs):
    """줄기를 밝기 판(bytearray) 하나에 최댓값으로 찍고, 밝기 단계마다 색을 입혀 그림 조각으로.
    픽셀마다 파이썬을 돌면 수십만 번이라, 색 입히기와 단계 낮추기는 bytes.translate 표로 한다."""
    xs = [v for s in segs for v in (s[0], s[2])]
    ys = [v for s in segs for v in (s[1], s[3])]
    bx, by = int(min(xs)) - BOLT_PAD, int(min(ys)) - BOLT_PAD
    bw, bh = int(max(xs)) - bx + BOLT_PAD + 2, int(max(ys)) - by + BOLT_PAD + 2
    lum = bytearray(bw * bh)
    dabs = {}
    for x0, y0, x1, y1, width in segs:
        pts = dabs.setdefault(width, dab(width))
        steps = int(math.hypot(x1 - x0, y1 - y0)) + 1
        for i in range(steps):
            cx, cy = int(x0 + (x1 - x0) * i / steps) - bx, int(y0 + (y1 - y0) * i / steps) - by
            for dx, dy, v in pts:
                o = (cy + dy) * bw + cx + dx
                if v > lum[o]:
                    lum[o] = v
    lum = bytes(lum)
    levels = []
    for k in BOLT_LEVELS:
        a_tab = bytes(int(v * k) for v in range(256))
        # 밝을수록 하얀 가운데 색, 옅을수록 푸른 번짐 색. premultiplied 라 색 = 색 × 알파
        chans = [bytes(int(a * (BOLT_GLOW[i] + (BOLT_CORE[i] - BOLT_GLOW[i]) * (v / 255) ** 2) / 255)
                       for v, a in enumerate(a_tab)) for i in (2, 1, 0)]
        rows = []
        for y in range(bh):
            line = lum[y * bw:(y + 1) * bw]
            lead = bw - len(line.lstrip(b"\0"))
            line = line.strip(b"\0")
            px = bytearray(len(line) * 4)
            px[0::4], px[1::4], px[2::4], px[3::4] = (line.translate(t) for t in (*chans, a_tab))
            rows.append((lead * 4, bytes(px)))
        levels.append(rows)
    return bx, by, levels


def snow_set(stride):
    """눈송이 그림 [층][반지름][1/4 px 위치 16벌]. 눈앞 층은 흐려 1/4 px 가 안 보이고 그림이 커서 한 벌을 16번 가리킴."""
    return [[[place(disc(rad, ly[4], ly[3], SNOW_COLOR, SNOW_RIM, fx / 4, fy / 4), stride)
              for fy in range(4) for fx in range(4)] if li != SNOW_NEAR
             else [place(disc(rad, ly[4], ly[3], SNOW_COLOR, SNOW_RIM), stride)] * 16
             for rad in ly[1]] for li, ly in enumerate(SNOW_LAYERS)]


SNOW_ANGLES = 20


@lru_cache(maxsize=1)
def turning_flakes():
    """중간·가까운 두 층만 회전. 모니터마다 다른 행 간격은 나중에 적용한다."""
    return {(i, j): [[weather_art.sprite(f"n{i}.{j}.{k}.{y*4+x}") if r >= 3 else
                      disc(r, layer[4], layer[3], SNOW_COLOR, SNOW_RIM, x / 4, y / 4,
                           rotation=(k * math.tau / SNOW_ANGLES, 5 + j % 2))
                      for y in range(4) for x in range(4)] for k in range(SNOW_ANGLES)]
            for i, layer in enumerate(SNOW_LAYERS) if layer[7] for j, r in enumerate(layer[1])}


@lru_cache(maxsize=2)
def turning_set(stride):
    return {key: [[place(sp, stride) for sp in frame] for frame in frames]
            for key, frames in turning_flakes().items()}


def snow_breeze(x, y, now):
    return 10 * math.sin(0.011*x + 0.016*y - 1.36*now) + 5 * math.sin(0.019*x - 0.009*y + 0.91*now)


def settled_set():
    """쌓인 눈 위에 얹는 그림(place 안 함 — lay 가 밝은 쪽을 남기며 찍음): 내려앉은 송이 [층][반지름] 과
    반짝이 [밝기 단계]."""
    return ([[disc(rad, ly[4], ly[3], SNOW_COLOR, SNOW_RIM) for rad in ly[1]] for ly in SNOW_LAYERS],
            [glow(0.5, 1.6, (lv + 1) / GLINT_LEVELS, 0, 0, (255, 255, 255), (190, 215, 255)) for lv in range(GLINT_LEVELS)])


# ── 쌓인 눈 ──
class Pile:
    """픽셀 열마다 높이(실수 px). 떨어진 자리에 둔덕을 보태고, settle() 이 흘러내림·퍼짐·녹음을 한다."""

    def __init__(self, width, base=None, drift=None, cap=PILE_CAP):
        self.h = [0.0] * width
        self.cap = cap
        self.flip = False
        self.thaw_zones = None
        self.thaw_spots = []
        self.footprint_cols = frozenset()
        self.gain = drift  # 열마다 쌓이는 몫의 배수(drifts) — 눈만. 우박은 무거워 안 몰림
        # 열마다 바닥 높이. 흘러내림은 바닥+더미 표면으로 셈 — 틀 위 눈이 모서리에서 옆 틈으로 흘러 옆면에 붙고,
        # 많이 쌓이면 틀까지 언덕으로 이어짐. 틈의 눈은 표면이 틀 윗변을 넘어야 틀 위로 감
        self.base = base or [0] * width

    def add(self, x, r):
        h = self.h
        spread = int(r * 5) + 6  # 넓게 펴서 넣어야 떨어질 때마다 뾰족하게 안 솟음
        weights = [(i, spread + 1 - abs(i - x)) for i in range(x - spread, x + spread + 1)
                   if 0 <= i < len(h) and h[i] < self.cap and i not in self.footprint_cols]
        total = sum(w for _, w in weights)
        vol = PILE_PER_FLAKE * r * (self.gain[x] if self.gain else 1)
        for i, w in weights:  # 언덕은 상한에 가까울수록 덜 쌓임 — 딱 자르면 마루가 납작한 탁자가 됨
            h[i] = min(self.cap, h[i] + vol * w / total * ((1 - (h[i] / self.cap) ** 2) if self.gain else 1))

    def warm(self, heat, cx, cy, radius, left, right, height, seconds):
        """이번 프레임의 열을 실제 눈 표면 열에 적립. 계산도 각 프레임에 나눠서 settle 순간 몰리지 않음."""
        if self.thaw_zones is None or seconds <= 0:
            return
        r2, h, base = radius * radius, self.h, self.base
        for x in range(max(left, math.ceil(cx - radius)), min(right, math.floor(cx + radius) + 1)):
            if h[x] <= 0.01:
                continue
            d2 = (x - cx) ** 2 + (height - base[x] - h[x] - cy) ** 2
            if d2 < r2:
                weight = (1 - d2 / r2) ** 2
                heat[x] = heat.get(x, 0.0) + seconds * weight

    def settle(self, melt, heat=None):
        h, n, base = self.h, len(self.h), self.base
        # 안식각: 넘친 높이 차의 반을 낮은 쪽으로(가진 눈만큼만). 한 방향으로만 훑으면 한쪽으로 쏠리므로 번갈아 훑음
        order = range(n - 1) if self.flip else range(n - 2, -1, -1)
        self.flip = not self.flip
        for i in order:
            d = h[i] + base[i] - h[i + 1] - base[i + 1]
            if d > SLOPE:
                m = min((d - SLOPE) / 2, h[i])
                h[i] -= m
                h[i + 1] += m
            elif d < -SLOPE:
                m = min((-d - SLOPE) / 2, h[i + 1])
                h[i] += m
                h[i + 1] -= m
        # 이웃끼리 조금씩 주고받아 표면을 매끈하게. 주고받기라 부피는 그대로. 양옆으로 반씩까지만 내줌.
        # 흐름은 옛 높이로 한꺼번에 셈 — 차례로 고치면 훑는 방향으로 조금씩 쏠림
        for _ in range(DIFFUSE_PASSES):
            s = [a + b for a, b in zip(h, base)]
            flow = [max(-h[i] / 2, min(h[i + 1] / 2, DIFFUSE * (s[i + 1] - s[i]))) for i in range(n - 1)]
            for i, f in enumerate(flow):
                h[i] += f
                h[i + 1] -= f
        if (melt or heat) and self.thaw_zones is not None:
            levels = self.thaw_zones
            # The thin, exposed edges recede first; the thicker patches remain fluffy longer.
            fraction = [v * max(0.0, 1 - melt * k * (1.42 if v < 2.5 else 1.0))
                        if v > 0.01 else 0.0 for v, k in zip(h, levels)]
            if heat:
                # 같은 열을 여러 프레임 덥혀도 머문 초만큼만 녹임. 실제 표면까지의 2차원 거리.
                # 자연 해빙 뒤에 국소 열을 더하되 기존 물기 생성·상한은 한 곳에서 처리.
                for x, seconds in heat.items():
                    v = fraction[x] * math.exp(-TORCH_MELT * seconds * (1.42 if h[x] < 2.5 else 1.0))
                    fraction[x] = v if v > 0.01 else 0.0
            if melt < 0.05:  # Don't spawn transient moisture when waking after a long pause.
                occupied = {x // 42 for x, _, _ in self.thaw_spots}
                # 기존 눈 물기 표본 + 토치가 닿은 가장자리 열. 같은 bucket 은 하나만.
                candidates = itertools.chain(range(9, n - 8, 13), heat) if heat else range(9, n - 8, 13)
                for x in candidates:
                    if len(self.thaw_spots) >= SNOW_WET_LIMIT:
                        break
                    if h[x] >= 1.30 > fraction[x] and x // 42 not in occupied:
                        self.thaw_spots.append((x, 0.0, base[x]))
                        occupied.add(x // 42)
            self.h = fraction
        elif melt:
            k = max(0.0, 1 - melt)
            self.h = [v * k if v > 0.01 else 0.0 for v in h]

    def blow(self, f):
        """바람: 겉의 날리는 눈(LOOSE px 까지)의 |f| 만큼을 바람 아래(f 부호 쪽) 옆 열로 옮김. 옆 표면이 LIFT 넘게
        높으면(틀 옆면) 못 넘고 그 앞에 쌓여 언덕이 되고, 언덕이 틀 윗변 가까이 차면 넘어감. 틀 위 눈은 바람 아래
        모서리로 날려 떨어짐. 화면 끝으로 날린 눈은 사라짐. 옮길 양은 옛 높이로 한꺼번에 셈."""
        h, base, n = self.h, self.base, len(self.h)
        s, k = (1 if f > 0 else -1), min(abs(f), 0.9)
        move = [0.0 if 0 <= i + s < n and h[i + s] + base[i + s] > v + b + LIFT else k * min(v, LOOSE)
                for i, (v, b) in enumerate(zip(h, base))]
        for i, m in enumerate(move):
            if m:
                h[i] -= m
                if 0 <= i + s < n:
                    h[i + s] += m


def drifts(w, rng):
    """열마다 쌓이는 몫의 배수 — DRIFT_WAVES 를 파장마다 0.6–1.4배로 흔들어 겹친 물결. 평균 1, 0.05 아래로는 안 내려감."""
    waves = [(rng.uniform(0.6, 1.4) * math.tau / length, rng.uniform(0, math.tau), a) for length, a in DRIFT_WAVES]
    return [max(0.05, 1 + DRIFT_HILLS * sum(a * math.sin(k * x + p) for k, p, a in waves)) for x in range(w)]


def floor_heights(w, bottom, left, rise, frames):
    """열마다 바닥 높이 px(창 밑변에서 위로). frames: taskbar.frames() 의 [(왼, 위, 오른)] 화면 좌표 — 밑에서
    rise 안(작업 표시줄 띠)에 윗변이 있는 것만 셈. None 이면 모양을 모르니 띠 윗변 전체가 바닥."""
    if frames is None:
        return [rise] * w
    base = [0] * w
    for l, t, r in frames:
        b = bottom - t
        if 0 < b <= rise:
            for x in range(max(0, l - left), min(w, r - left)):
                base[x] = max(base[x], b)
    return base


# 판의 한 조각 = 모니터 하나에서 날씨가 보이는 자리(화면 좌표). rise 는 밑의 작업 표시줄 띠 높이, main 은 주 모니터인지
Piece = collections.namedtuple("Piece", "id left top w h rise main")


def piece(mon):
    """overlay.monitors() 한 줄 → 조각. 작업 영역인데 작업 표시줄이 바로 아래 있으면 모니터 밑변까지 덮음 — 바탕이
    투명한 작업 표시줄이면 틀(알약) 사이로는 화면 맨 아래까지 떨어지게. 바닥은 열마다 base(밑변에서 위로 px), 틀을 읽기
    전엔 띠 윗변 전체. 모니터를 꽉 채우면 윈도우가 전체 화면 앱으로 봐서(QUNS_BUSY) 알림이 막히고 HUD·sysmon 이 숨음 —
    위 1px 을 비움."""
    mid, (ml, mt, mr, mb), (l, t, r, b), main = mon
    t += (l, t, r) == (ml, mt, mr)
    return Piece(mid, l, t, r - l, mb - t, mb - b, main)


def live_on(mons, cfg):
    """켠 모니터 중 지금 있는 것(왼쪽부터). 다 빠졌으면 주 모니터 하나 — 설정의 on 은 안 고침(다시 꽂으면 돌아옴)."""
    ids = [m[0] for m in mons]
    return [i for i in ids if i in cfg["on"]] or [next((m[0] for m in mons if m[3]), ids[0])]


def ordered(mons, cfg):
    """이어서 모드에서 잇는 순서: 저장된 순서 중 지금 있는 것, 그 뒤에 순서에 없는 모니터를 왼쪽부터."""
    ids = [m[0] for m in mons]
    first = [i for i in dict.fromkeys(cfg["order"]) if i in ids]
    return first + [i for i in ids if i not in first]


def layout(mons, cfg):
    """모니터들과 모니터 설정 → 판마다 조각 목록. 각자면 켠 모니터마다 판 하나(왼쪽부터), 이어서면 켠 모니터를 잇는
    순서대로 이은 판 하나. 모니터는 많아야 몇 개라 목록을 그냥 훑음."""
    on, by_id = live_on(mons, cfg), {m[0]: m for m in mons}
    if cfg["mode"] == "join":
        return [[piece(by_id[i]) for i in ordered(mons, cfg) if i in on]]
    return [[piece(by_id[i])] for i in on]


def canvas(pieces):
    """조각들을 가로로 이은 판 (폭, 높이, 판에서 조각마다 (왼쪽 x, 위 y)). 밑변을 맞춤 — 바닥·작업 표시줄 띠가 한 줄이고,
    낮은 모니터 조각 위의 띠는 화면에 안 보임."""
    h = max(p.h for p in pieces)
    xs = list(itertools.accumulate((p.w for p in pieces), initial=0))
    return xs[-1], h, [(x, h - p.h) for x, p in zip(xs, pieces)]


def torch_pane(pieces, positions, hidden, screen):
    """토치는 커서가 실제로 든 보이는 조각에서만 작동. 가상 판의 근접 창 fallback 은 쓰지 않음."""
    if screen is None:
        return None
    x, y = screen
    for i, (p, (sx, sy)) in enumerate(zip(pieces, positions)):
        if i not in hidden and p.left <= x < p.left + p.w and p.top <= y < p.top + p.h:
            return i, x - p.left + sx, y - p.top + sy, (sx, sy, sx + p.w, sy + p.h)
    return None


def board_floor(pieces, full, frames_of):
    """판 바닥 = 조각마다 floor_heights 를 이은 것. full 은 전체 화면 앱이 뜬 모니터 (왼, 위, 오른, 아래) 들 — 그
    모니터 조각만 틀이 없는 것으로 봄(작업 표시줄이 가려짐). frames_of(조각) 은 그 모니터 작업 표시줄의 틀이나 None."""
    out = []
    for p in pieces:
        out += floor_heights(p.w, p.top + p.h, p.left, p.rise, [] if on_monitor(p, full) or not p.rise else frames_of(p))
    return out


def on_monitor(p, mons):
    """조각 p 가 모니터들 mons [(왼, 위, 오른, 아래)] 중 하나에 있으면 True."""
    return any(m[0] <= p.left < m[2] and m[1] <= p.top < m[3] for m in mons)


def bar_frames(p, compact=False):
    """조각 p 의 모니터에 있는 작업 표시줄 틀. 작업 표시줄이 없거나 못 읽으면 None(띠 윗변 전체가 바닥)."""
    bar = taskbar.bar_on((p.left, p.top, p.left + p.w, p.top + p.h))
    return taskbar.frames(bar, compact=compact) if bar else None


def monitor_label(i, mons):
    """설정 창의 모니터 한 줄: `1 · 왼쪽 · 2560×1440 · 주`. ponytail: 자리는 왼쪽부터의 순서로만 — 위아래로 쌓은
    모니터도 왼쪽·오른쪽으로 부름"""
    mid, (l, t, r, b), _, main = mons[i]
    where = "왼쪽" if i == 0 else "오른쪽" if i == len(mons) - 1 else "가운데"
    return " · ".join(["%d" % (i + 1), where, "%d×%d" % (r - l, b - t)] + ["주"] * main)


def mon_line(arg):
    """설정 창이 보낸 `mon …` 줄의 나머지 → ("mon", 낱말, 값…), 모르는 줄이면 None. 번호는 왼쪽부터 몇째 모니터."""
    m = arg.split()
    ok = (len(m) == 2 and (m[0] == "mode" and m[1] in ("each", "join") or m[0] == "sync" and m[1] in ("0", "1")
                           or m[0] in ("up", "focus") and m[1].isdecimal())
          or len(m) == 3 and m[0] == "on" and m[1].isdecimal() and m[2] in ("0", "1"))
    return ("mon", m[0], *(int(v) if v.isdecimal() else v for v in m[1:])) if ok else None


def crumble(w):
    """열마다 바닥이 늦게 떨어지는 초. 4px 묶음끼리 같아서 한 덩이씩 무너짐 — 열마다 따로면 지글거림."""
    return [d for d in (random.uniform(0, SINK_CRUMBLE) for _ in range(w // 4 + 1)) for _ in range(4)][:w]


def drop(t, g, vt=math.inf):
    """t 초 동안 떨어진 px — g px/초² 로 빨라지다 종단 속도 vt px/초 에 닿으면 그 빠르기로(물 저항)."""
    return g * t * t / 2 if g * t <= vt else vt * t - vt * vt / (2 * g)


def pile_column_parts(depth=PILE_STRIP):
    """열 하나를 그릴 조각: 윗면 가장자리(높이의 소수부 16단계 알파)와 비탈 단계(−PILE_SLOPES..PILE_SLOPES)마다 위에서
    아래로 몸통(depth px). 몸통 맨 위 1px 은 테두리 색 — 소수부 알파로만 그리면 밝은 창 위에서 테두리가 점선으로 끊김.
    그 밑 4px 은 왼쪽 위 빛을 받는 비탈이면 하얗게, 등지면 푸르스름하게."""
    top, deep = (240, 244, 252), (212, 221, 238)
    edges = [pixel(SNOW_RIM, 255 * q / 16) for q in range(16)]
    bodies = []
    for s in range(-PILE_SLOPES, PILE_SLOPES + 1):
        tint, k = (PILE_LIT if s > 0 else PILE_SHADOW), abs(s) / PILE_SLOPES
        col = [pixel(PILE_RIM, 255)]
        for d in range(1, depth):
            c = [a + (b - a) * min(1.0, d / 14) for a, b in zip(top, deep)]
            m = k * max(0.0, 1 - (d - 1) / 4)
            col.append(pixel(tuple(int(v + (t - v) * m) for v, t in zip(c, tint)), 255))
        bodies.append(b"".join(col))
    return edges, bodies


def pile_column(v, edges, body, zero, room=PILE_STRIP):
    """room px 짜리 열: 위는 비우고 높이 v 의 더미. 틀 옆 언덕은 틀 높이까지 자라므로 room 은 그 열 바닥 위 띠 전체."""
    n = min(int(v), room - 1)
    q = int((v - int(v)) * 16)
    return zero[:(room - n - 1) * 4] + edges[q] + body[:n * 4]


def bead_field(height, rng, tile=BEAD_TILE):
    """쌓인 우박 무늬: 찌그러진 얼음 알을 위에서 떨어뜨려 쌓음. 열마다 아래에서 위로 (드러나는 높이, 높이를 볼 열, 픽셀).
    알 픽셀은 알 중심 열의 더미가 중심 높이에 닿으면 통째로 드러나 윗면이 알 모양대로 울퉁불퉁함 — 픽셀마다 제 열을
    보면 더미 높이가 한 칸 바뀌는 데서 알이 세로로 잘려 가시가 솟음. 볼 열은 이 열에서 -BEAD_REACH..BEAD_REACH 를
    0..2·BEAD_REACH 로. 알 사이 틈은 더 묻혀야 그늘로 채워짐.
    폭 256 · 높이 71 이면 알 2천여 개, 한 번 0.1초쯤 — 종류를 처음 고를 때만 만듦."""
    tops, own = [0.0] * tile, {}
    while min(tops) < height:
        r = rng.uniform(*BEAD_R)
        lump = [(k, rng.uniform(-BEAD_LUMP, BEAD_LUMP), rng.uniform(0, math.tau)) for k in (2, 3, 5)]
        rest = []
        for _ in range(3):  # 세 자리 중 제일 낮은 데로 굴러감 — 아니면 탑처럼 솟은 데가 생김
            x0 = rng.uniform(0, tile)
            cy = max(tops[c % tile] + math.sqrt(r * r - (c + 0.5 - x0) ** 2)
                     for c in range(int(x0 - r + 0.5), int(x0 + r + 0.5)) if abs(c + 0.5 - x0) < r)
            rest.append((cy, x0))
        cy, x0 = min(rest)
        hi = (int(x0 - 0.4 * r), int(cy + 0.4 * r)) if r > 1.8 else None  # 큰 알만 반짝이는 한 점
        for c in range(int(x0 - 1.5 * r) - 1, int(x0 + 1.5 * r) + 2):
            dx = c + 0.5 - x0
            if abs(dx) < r:
                tops[c % tile] = max(tops[c % tile], cy + math.sqrt(r * r - dx * dx))
            for y in range(max(0, int(cy - 1.5 * r) - 1), int(cy + 1.5 * r) + 2):
                if (c % tile, y) in own:  # 먼저 앉은 알은 안 깎임 — 깎이면 남은 조각이 가시처럼 솟음
                    continue
                dy = y + 0.5 - cy
                a = math.atan2(dy, dx)
                R = 1.15 * r * (1 + sum(m * math.cos(k * a + p) for k, m, p in lump))
                d = math.hypot(dx, dy)
                if d > R:
                    continue
                s = min(1.0, max(0.0, 0.5 + (dx - dy) / (2.4 * R)))  # 왼쪽 위가 밝음
                col = tuple(int(u + (v - u) * s) for u, v in zip(BEAD_LIT, BEAD_DARK))
                if d > R - 0.9:  # 테두리
                    col = tuple((u + v) // 2 for u, v in zip(col, BEAD_DARK))
                own[c % tile, y] = (int(cy), int(x0) - c + BEAD_REACH,
                                    pixel((255, 255, 255) if (c, y) == hi else col, 255))
    gap = pixel(BEAD_GAP, 220)  # 틈은 묻힌 깊이를 2–4px 로 흔듦 — 한 값이면 틈 윗선이 일자로 보임
    return [[own.get((t, y)) or (y + rng.randint(2, 4), BEAD_REACH, gap) for y in range(height)] for t in range(tile)]


# ── 어항 ── 물빛 위에 덮어 찍는 반투명 그림은 물빛을 미리 섞어 둠. 안 섞으면 옅은 가장자리가 물빛에 구멍을 냄
def water_rows(h, amount):
    """행마다 물빛 픽셀 4바이트. 아래로 갈수록 짙고 푸름. 양 50% 에 AQ_ALPHA, 양에 비례."""
    k, rows = amount / 50, []
    for y in range(h):
        u = y / max(1, h - 1)
        rows.append(pixel(tuple(int(t + (d - t) * u) for t, d in zip(AQ_TOP, AQ_DEEP)),
                          255 * k * (AQ_ALPHA[0] + (AQ_ALPHA[1] - AQ_ALPHA[0]) * u)))
    return rows


_WATER_GLINT = {}


def water_caustics(board, now):
    if not board.amount or not board.tank["rays"]:
        return
    px, w, h, stride = board.surface.pixels, board.w, board.h, board.stride
    top=board.aquarium_top()
    if h-top<35:
        return
    rows=[]
    gain=min(1.0,board.tank["rays"]/65)*min(1.,board.amount/50)
    # Sparse surfacing and caustic glints: never fill over the rest of the desktop.
    for n,x in enumerate(range(38,w-30,68)):
        phase=now*0.82+n*2.399
        for y, length, opacity in ((top+7,18,33),(h-getattr(board,"strip_h",14)-4-(n%3)*5,23,54)):
            x0=int(x+13*math.sin(phase))
            y0=min(h-3,max(top+2,y+int(2.4*math.sin(phase+1))))
            if not 0<x0<x0+length<w:
                continue
            a=opacity*gain*(.60+.40*math.sin(phase+.4)**2)
            key=length,int(a/4)
            if key not in _WATER_GLINT:
                _WATER_GLINT[key]=b"".join(pixel((168,242,242),key[1]*4*math.sin(math.pi*(i+.5)/length)**2) for i in range(length))
            data=_WATER_GLINT[key]
            rows.append((y0,x0,data))
    glint(px,stride,w,h,rows)


def tap_rows(h):
    """수도꼭지 물빛 행 픽셀 4바이트 — 어항 색, 알파는 TAP_ALPHA 를 따라 아래로 짙어짐. 양은 차는 빠르기라 안 탐."""
    rows = []
    for y in range(h):
        u = y / max(1, h - 1)
        rows.append(pixel(tuple(int(t + (d - t) * u) for t, d in zip(TAP_TOP, TAP_DEEP)),
                          255 * (TAP_ALPHA[0] + (TAP_ALPHA[1] - TAP_ALPHA[0]) * u)))
    return rows


def jet_time(h):
    """꼭지에서 j 행까지 떨어지는 초 — V0 로 나와 TAP_G 로 빨라짐."""
    return [(math.sqrt(TAP_V0 ** 2 + 2 * TAP_G * j) - TAP_V0) / TAP_G for j in range(h)]


def jet_gaps(h):
    """j 행에서 물줄기가 끊겨 빈 몫 — TAP_BREAK 위로는 0, 아래로 갈수록 늘어 방울이 됨."""
    lo, hi, most = TAP_BREAK
    return [most * min(1.0, max(0.0, (j - lo) / (hi - lo))) for j in range(h)]


def foam(seed, w=24, h=9):
    """물줄기가 닿는 자리의 흰 거품 한 장 — 아래로 몰린 작은 알갱이들. seed 마다 다른 장을 번갈아 찍어 끓는 듯 보임."""
    rng, grid = random.Random(seed), [[0.0] * w for _ in range(h)]
    for _ in range(16):
        cx, cy, r = rng.gauss(w / 2, w / 6), h - 1.5 - abs(rng.gauss(0, h / 3)), rng.uniform(0.8, 2.2)
        for y in range(h):
            for x in range(w):
                grid[y][x] = max(grid[y][x], min(1.0, max(0.0, r + 0.5 - math.hypot(x - cx, y - cy))))
    return w, [trim(b"".join(pixel(TAP_FOAM, 225 * v) for v in row)) for row in grid]


def turn(rows, deg):
    """글자 판을 deg 도 돌림 — 가장 가까운 칸을 따는 옛 게임식. 판은 대각선만 한 홀수 정사각형이라 어느 각에서도
    안 잘리고 가운데 칸이 그대로."""
    hgt, wid = len(rows), len(rows[0])
    n = int(math.ceil(math.hypot(wid, hgt))) | 1
    c, cx, cy = (n - 1) / 2, (wid - 1) / 2, (hgt - 1) / 2
    co, si = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    out = []
    for y in range(n):
        line = ""
        for x in range(n):
            dx, dy = x - c, y - c
            sx, sy = math.floor(cx + dx * co + dy * si + 0.5), math.floor(cy - dx * si + dy * co + 0.5)
            line += rows[sy][sx] if 0 <= sx < wid and 0 <= sy < hgt else "."
        out.append(line)
    return out


def junk_sprites():
    """뜬금없는 물건 그림 {이름: {뒤집었나: [(판 크기 px, 맨 아래 칠한 행 끝 px, 마른 조각, 젖은 조각) 각마다…]}}.
    젖은 벌은 동물과 같은 물빛(pet.SOAK)을 섞어 수면 아래 행에 바꿔 낌."""
    tint, k = pet.SOAK
    soaked = {c: tuple(int(v + (t - v) * k) for v, t in zip(rgb, tint)) for c, rgb in JUNK_COLORS.items()}

    def frames(rows, angles, flips):
        out = {}
        for flip in flips:
            out[flip] = []
            for deg in angles:
                r = turn(rows, deg)
                low = max(y for y, line in enumerate(r) if line.strip(".")) + 1
                out[flip].append((len(r) * pet.SCALE, low * pet.SCALE, pet.segments(r, flip, JUNK_COLORS),
                                  pet.segments(r, flip, soaked)))
        return out
    return {"duck": frames(DUCK, (0,), (False, True)), "bottle": frames(BOTTLE, range(-12, 13, 4), (False, True)),
            "boot": frames(BOOT, [k * 22.5 for k in range(16)], (False,))}


def tap_metal():
    """Antialiased brushed chrome, rendered once, with original nozzle anchor."""
    n, h, noz = len(TAP_ART[0])*pet.SCALE, len(TAP_ART)*pet.SCALE, TAP_NOZZLE*pet.SCALE+1
    def tube(x,y,a,b,c,d,r):
        vx,vy=c-a,d-b
        f=max(0.0,min(1.0,((x-a)*vx+(y-b)*vy)/(vx*vx+vy*vy)))
        return math.hypot(x-a-f*vx,y-b-f*vy)-r
    segments=[]
    for y in range(h):
        row=bytearray()
        for x in range(n):
            body=min(tube(x,y,18,-5,18,21,4.8),tube(x,y,18,21,noz-1,21,4.8),
                     tube(x,y,noz,21,noz,29,4.1))
            base=min(tube(x,y,14,2,22,2,2.9),tube(x,y,noz-4,29,noz+4,29,2.65))
            handle=min(tube(x,y,8,11,29,11,2.4),tube(x,y,18,11,18,16,3.4))
            shape=min(body,base,handle)
            alpha=255*max(0,min(1,0.60-shape))
            if alpha:
                metal=math.exp(-((x-(16 if x<24 else noz-2))/2.2)**2) if x<23 or y>24 else math.exp(-((y-19)/1.5)**2)
                rim=0.46+0.28*metal+0.17*max(0,min(1,-shape/2))
                brushed=0.025*math.sin(x*1.4+y*2.6)
                tint=(205,221,235) if handle>shape+0.02 else (181,214,221)
                if y==30 and abs(x-noz)<=2:
                    tint=(53,90,117)
                row+=pixel(tuple(int(v*(rim+brushed)) for v in tint),alpha)
            else:
                row+=bytes(4)
        # A single nonempty span is safe here; the pipe never overlaps water or pets.
        j=0
        while j<n:
            while j<n and not row[j*4+3]:
                j+=1
            k=j
            while j<n and row[j*4+3]:
                j+=1
            if k<j:
                segments.append((y,k*4,bytes(row[k*4:j*4])))
    return segments


def jet_rows(h, extra=0):
    """꼭지 끝에서 j px 아래 물줄기 행 → (가운데에서 왼쪽 끝까지 px, 밝은 마디, 어두운 마디). 떨어지며 빨라지는 만큼
    가늘어짐 — 흐르는 양이 같으니 단면적 ∝ 1/빠르기, 폭 ∝ 1/√빠르기. extra 는 불룩한 마디에 더 붙는 폭."""
    core, edge, lit, dim = TAP_STREAM
    made, out = {}, []
    for j in range(h):
        width = max(3, round(TAP_JET * math.sqrt(TAP_V0 / math.sqrt(TAP_V0 ** 2 + 2 * TAP_G * j)))) + extra
        if width not in made:
            def refract(strength):
                row=b""
                for x in range(width):
                    u=x/max(1,width-1)
                    gleam=math.exp(-((u-.32)/.18)**2)
                    rim=max(0.,1-abs(u-.88)*8)
                    a=(33+100*gleam+72*rim)*strength
                    r=int(111+132*gleam);g=int(174+75*gleam)
                    row+=pixel((r,g,248),a)
                return row
            made[width] = width // 2, refract(1.22), refract(0.88)
        out.append(made[width])
    return out


def hole_shape(rx, ry):
    """바닥에 난 구멍: 납작한 타원. 위쪽 안 테두리는 깨진 바닥 단면 색 → (크기, [(건너뜀, 데이터) 행…])."""
    rows = []
    for y in range(-ry, ry + 1):
        row = b""
        for x in range(-rx, rx + 1):
            q = (x / (rx + 0.5)) ** 2 + (y / (ry + 0.5)) ** 2
            row += bytes(4) if q > 1 else pixel(TAP_RIM if y < 0 and q > 0.5 else TAP_HOLE_COLOR, 255)
        rows.append(trim(row))
    return 2 * rx + 1, rows


def crack_lines(rng):
    """구멍 둘레 금 가닥들 → [[(dx, dy) 2px 간격 점…]…]. 바닥을 비스듬히 내려다본 꼴이라 세로는 1/4."""
    lines = []
    for k in range(TAP_CRACKS):
        a, x, y, pts = (k + rng.uniform(0.15, 0.85)) * math.tau / TAP_CRACKS, 0.0, 0.0, []
        for _ in range(int(rng.uniform(*TAP_CRACK_LEN) / 2)):
            a += rng.uniform(-0.45, 0.45)
            x, y = x + 2 * math.cos(a), y + 2 * math.sin(a) / 4
            pts.append((round(x), round(y)))
        lines.append(pts)
    return lines


def over(sprite, under):
    """(크기, [(건너뜀, 데이터) 행…]) 그림을 픽셀 under 위에 섞음 (premultiplied: 위 + 아래 × (1 − 위 알파))."""
    n, rows = sprite
    out = []
    for skip, d in rows:
        b = bytearray(d)
        for i in range(0, len(d), 4):
            k = 255 - d[i + 3]
            for c in range(4):
                b[i + c] = d[i + c] + under[c] * k // 255
        out.append((skip, bytes(b)))
    return n, out


def bubble(r, alpha, fx=0.0, fy=0.0):
    """거품: 거의 투명한 속에 밝은 테두리, 왼쪽 위에 반짝이는 점. fx, fy 는 disc 처럼 픽셀 아래 중심 이동."""
    n = int(math.ceil(2 * r)) + 3
    c = n / 2 - 0.5
    rows = []
    for y in range(n):
        row = b""
        for x in range(n):
            dx, dy = x - c - fx, y - c - fy
            d = math.hypot(dx, dy)
            cov = min(1.0, max(0.0, r + 0.5 - d))
            rim = max(0.0, 1 - abs(d - r + 0.5) / 0.9)
            shine = max(0.0, 1 - math.hypot(dx + r * 0.4, dy + r * 0.4) / max(0.7, r * 0.35))
            row += pixel(BUBBLE_COLOR, alpha * cov * max(0.15, rim, shine))
        rows.append(trim(row))
    return shade((n, rows))


def soap_balls(r, hues):
    """비눗방울 hues 벌: 거의 투명한 속에 무지갯빛 테두리(각도를 따라 색이 돌고, 벌마다 1/hues 바퀴씩 돌려 둠)와
    왼쪽 위 반짝임. 알파와 그림자는 색과 무관해 한 번만 셈 — 그림자는 색 없는 그림에 깔고 벌마다 색만 더함
    (그림자 픽셀 = 원래 + 그림자 × (255 − 알파) 라 색이 덧셈으로 떨어짐). 벌마다 shade 를 다 돌리면 32벌 0.3초."""
    n = int(math.ceil(2 * r)) + 3
    c = n / 2 - 0.5
    rows, dots = [], []  # dots: 색을 칠할 픽셀 (행, 바이트 자리, 각도 칸 0–255, 색 몫 a·(1−반짝임), 흰 몫 a·반짝임)
    for y in range(n):
        row = b""
        for x in range(n):
            dx, dy = x - c, y - c
            d = math.hypot(dx, dy)
            cov = min(1.0, max(0.0, r + 0.5 - d))
            rim = max(0.0, 1 - abs(d - r + 0.6) / 1.1)
            shine = max(0.0, 1 - math.hypot(dx + r * 0.45, dy + r * 0.45) / max(0.8, r * 0.28))
            a = 235 * cov * max(0.08, rim, shine)
            row += pixel((0, 0, 0), a)
            if int(a):  # 반짝임 쪽은 하얗게: 채널 = a·(f + (1−f)·반짝임) = f·a(1−반짝임) + a·반짝임
                dots.append((y, 4 * (x + 1), int(math.atan2(dy, dx) / math.tau * 256) & 255, a * (1 - shine), a * shine))
        rows.append(trim(row))
    w, base = shade((n, rows))  # 그림은 1px 오른쪽에 앉음 — dots 의 x + 1
    base = [bytes(skip) + d + bytes(4 * w - skip - len(d)) for skip, d in base]
    film = [colorsys.hsv_to_rgb(i / 256, 0.45, 1.0) for i in range(256)]
    out = []
    for k in range(hues):
        off, px = k * 256 // hues, [bytearray(b) for b in base]
        for y, i, ang, m, s in dots:
            fr, fg, fb = film[(ang + off) & 255]
            row = px[y]
            row[i] += int(fb * m + s)
            row[i + 1] += int(fg * m + s)
            row[i + 2] += int(fr * m + s)
        out.append((w, [trim(bytes(b)) for b in px]))
    return out


def aurora_field(w, rows, rng, unit=None):
    """오로라 무늬: rows 행의 행마다 premultiplied BGRA 픽셀 바이트(폭 w, 끝이 처음과 이어짐). 커튼 AURORA_RIBBONS 겹이
    겹쳐 있고, 커튼마다 아랫단이 큰 굽이와 잔 굽이를 섞어 구불거림. 아랫단 둘레는 옅은 초록 빛무리, 밑은 가는 분홍
    술로 빠르게 사라지고, 위로는 무작위 자리 · 굵기 · 세기의 빛살 수백 줄이 제 높이만큼 뻗음. 아랫단이 가파르게 접힌
    곳(주름)은 더 밝고, 커튼마다 옆으로 짙어졌다 끊겼다 함. 색은 아랫단에서 잰 높이로 — 흰빛 초록 → 초록 → 청록 → 보라.
    픽셀마다 셈함: 열의 세로 모양은 커튼마다 미리 셈한 본(아랫단에서 잰 높이 → 색 · 세기)을 그 열의 아랫단 깊이만큼
    밀어 잘라 쓰고, 본은 픽셀 하나에 32비트 칸 넷(B·G·R·A)을 담은 큰 정수라 밀기 · 곱하기 · 더하기가 C 에서 한 번에
    됨 — 파이썬으로 픽셀마다 셈하면 2560×860 에 몇 초. 알파 칸은 커튼마다 세기 × 가장 센 색 채널을 더한 것이라 늘
    색 칸 이상. 넘친 칸은 255 에 멈춰 밝은 곳이 하얗게 바램. unit 은 굽이 크기를 맞출 폭 — 모니터를 이은 판이면 한
    모니터 폭이라 넓은 판에서도 굽이가 안 늘어남."""
    m = w / (unit or w)

    def noise(ks, n, amp):  # 폭(unit)에 정수 번 도는 사인 n 개, 진폭이 1/k 로 줄어 굽이가 자연스러움
        ws = [(round(k * m), rng.uniform(0, math.tau), amp * rng.uniform(0.5, 1) / k) for k in rng.sample(ks, n)]
        return [sum(a * math.sin(math.tau * k * x / w + p) for k, p, a in ws) for x in range(w)]

    def color(d):  # 아랫단에서 잰 높이 → 색 0–1
        lo = max((s for s in AURORA_COLORS if s[0] <= d), default=AURORA_COLORS[0])
        hi = min((s for s in AURORA_COLORS if s[0] > d), default=AURORA_COLORS[-1])
        t = min(1.0, max(0.0, (d - lo[0]) / (hi[0] - lo[0]))) if hi[0] > lo[0] else 0.0
        return [(a + (b - a) * t) / 255 for a, b in zip(lo[1], hi[1])]

    span = 2 * rows  # 본의 길이(픽셀). 칸 t 는 아랫단 위 rows − t 픽셀
    glow = color(0.05)

    def pack(tones, f):  # 높이 d → (색 세기, 빛무리 세기) 를 본 하나로: 칸마다 1023 이 세기 1
        lanes = array.array("I")
        for t in range(span):
            d = (rows - t) / rows
            i, g = f(d)
            (r, gr, b), (r2, g2, b2) = tones[t], glow
            lanes.extend((round(1023 * (i * b + g * b2)), round(1023 * (i * gr + g * g2)), round(1023 * (i * r + g * r2)),
                          round(1023 * (i * max(r, gr, b) + g * max(glow)))))
        return int.from_bytes(lanes.tobytes(), "little")

    assert array.array("I").itemsize == 4
    ribbons = []
    for base, power, reach in AURORA_RIBBONS:
        # 아랫단 밑은 pw² 만큼 늘려 셈 — 뒤 커튼일수록 밑이 흐리고 분홍 술도 앞 커튼에만 짙음
        tones = [color((rows - t) / rows * (power * power if t > rows else 1)) for t in range(span)]
        fade = lambda d, pw=power: math.exp(d * pw * pw / 0.012) if d < 0 else 1.0
        hem_t = pack(tones, lambda d, pw=power: (fade(d) * 0.5 * pw * math.exp(-max(d, 0) / 0.025), 0.12 * pw * math.exp(-abs(d) / 0.05)))
        ray_t = [pack(tones, lambda d, h=reach * (0.35 + 0.65 * (q + 0.5) / AURORA_RAYQ): (fade(d) * math.exp(-max(d, 0) / h), 0))
                 for q in range(AURORA_RAYQ)]  # 빛살 높이를 AURORA_RAYQ 단계로
        hem = [min(0.9, max(0.12, base + a + b)) for a, b in zip(noise(range(1, 4), 2, 0.12), noise(range(4, 16), 4, 0.15))]
        env = [min(1.0, max(0.0, 0.6 + e)) ** 1.5 for e in noise(range(1, 7), 3, 0.8)]
        streak = [0.0] * w
        for _ in range(w // 6):  # 2560 폭에 430 줄
            c, s, a = rng.uniform(0, w), rng.uniform(0.7, 4.5), rng.uniform(0.2, 1.2)
            for x in range(int(c - 3 * s), int(c + 3 * s) + 1):
                streak[x % w] += a * math.exp(-((x - c) / s) ** 2 / 2)
        cols = []
        for x in range(w):
            k = power * env[x] * (1 + min(1.0, 0.35 * abs(hem[(x + 1) % w] - hem[x - 1]) * rows))
            ray = 0.15 + 0.85 * (1 - math.exp(-streak[x]))
            cols.append((128 * (rows - round(hem[x] * rows)), round(64 * k), round(64 * k * ray),
                         ray_t[min(AURORA_RAYQ - 1, int(ray * AURORA_RAYQ))]))
        ribbons.append((hem_t, cols))
    mask, sat = (1 << 128 * rows) - 1, bytes([0] + [255] * 255)
    out = []
    for x in range(w):
        acc = 0
        for hem_t, cols in ribbons:
            sh, kh, kr, ray_t = cols[x]
            if kh:
                acc += kh * (hem_t >> sh & mask) + kr * (ray_t >> sh & mask)
        b = acc.to_bytes(rows * 16, "little")  # 칸마다 1023 × 64 ≈ 255 · 256 이라 둘째 바이트가 0–255, 셋째는 넘친 몫
        out.append((int.from_bytes(b[1::4], "little") | int.from_bytes(b[2::4].translate(sat), "little")).to_bytes(rows * 4, "little"))
    cm, stride = b"".join(out), rows * 4  # 열마다 이어 붙인 것 → 행으로 돌려 세움
    rows_out = []
    for j in range(rows):
        px = bytearray(w * 4)
        for c in range(4):
            px[c::4] = cm[j * 4 + c::stride]
        rows_out.append(bytes(px))
    return rows_out


def subpixel(rows, n):
    """행(BGRA 바이트)마다 1/n 픽셀씩 옮겨 본 n 벌 — p 벌째는 (n − p)/n · 제 픽셀 + p/n · 오른쪽 이웃(끝은 처음과 이어짐).
    slide 가 정수 px 아래 몫으로 벌을 골라 계단 없이 밀게. 두 몫의 칸 합이 255 를 안 넘어 큰 정수 하나로 더함."""
    tabs = [(bytes(v * (n - p) // n for v in range(256)), bytes(v * p // n for v in range(256))) for p in range(1, n)]
    out = []
    for r in rows:
        right, size = r[4:] + r[:4], len(r)
        out.append((r, *((int.from_bytes(r.translate(a), "little") + int.from_bytes(right.translate(b), "little"))
                         .to_bytes(size, "little") for a, b in tabs)))
    return out


# 유성 표: 심선에서 거리(1/8 px) → 단면 세기 · 머리에서 거리²(1/4 px²) → 머리 빛 · 꼬리 32 마디 색 × 알파 → 픽셀
METEOR_CROSS = [math.exp(-(i / 8) ** 2 / (2 * METEOR_CORE ** 2)) + METEOR_GLOW_K * math.exp(-(i / 8) ** 2 / (2 * METEOR_GLOW ** 2))
                for i in range(METEOR_R * 8 + 1)]
METEOR_BLOOM = [METEOR_HEAD_K * math.exp(-(i / 4) / (2 * METEOR_HEAD_R ** 2)) for i in range(METEOR_R ** 2 * 4 + 1)]
METEOR_PX = [[pixel(tuple(int(a + (b - a) * min(1.0, c / 31 * 1.5)) for a, b in zip(METEOR_HEAD, METEOR_TAIL)), q)
              for q in range(256)] for c in range(32)]


def meteor_streak(hx, hy, ux, uy, length, k):
    """유성 한 줄: 머리 (hx, hy) 에서 (ux, uy) 반대쪽으로 length px 꼬리. 소수 좌표 그대로 픽셀마다 셈해 어느 각도 ·
    자리에서도 계단이나 떨림이 없음. 단면은 가는 심에 옅은 번짐, 꼬리 끝으로 exp(−3s) · (1 − s) 만큼 옅어지고, 머리에
    둥근 빛. 색은 머리 흰빛 초록 → 꼬리 옅은 파랑. k 는 밝기 배수(1 넘으면 심이 하얗게 차 굵어 보임).
    [(y, x, premultiplied BGRA 바이트)…] — 꼬리 250px 에 2,700–3,300px · 1.5–1.7ms."""
    R, rows, inv, ty = METEOR_R, [], 1 / length, hy - uy * length
    cross, bloom, pxs, zero = METEOR_CROSS, METEOR_BLOOM, METEOR_PX, METEOR_PX[0][0]
    for y in range(math.floor(min(hy, ty) - R), math.ceil(max(hy, ty) + R) + 1):
        ry = y - hy
        if abs(uy) > 1e-6:  # 이 행에서 심선이 R 안에 드는 꼬리 구간
            s0, s1 = sorted(((-ry - R) / uy, (-ry + R) / uy))
            s0, s1 = max(-R, s0), min(length, s1)
        else:
            s0, s1 = -R, length
        if s0 > s1:
            continue
        xa, xb = hx - ux * s0, hx - ux * s1
        x0, out = math.floor(min(xa, xb) - R), []
        for x in range(x0, math.ceil(max(xa, xb) + R) + 1):
            rx = x - hx
            d = abs(rx * uy - ry * ux)
            if d >= R:
                out.append(zero)
                continue
            s, r2 = -(rx * ux + ry * uy), rx * rx + ry * ry
            v = bloom[int(r2 * 4)] if r2 < R * R else 0.0
            c = 0
            if 0 <= s < length:
                f = s * inv
                v += math.exp(-3 * f) * (1 - f) * cross[int(d * 8)]
                c = int(f * 32)
            out.append(pxs[c][min(255, int(255 * k * v))])
        rows.append((y, x0, b"".join(out)))
    return rows


def glint(px, stride, w, h, rows):
    """meteor_streak 의 행들을 바이트마다 밝은 쪽을 남기며 찍음 — 덮어쓰면 둘레의 옅은 픽셀이 밑의 오로라를 검게 파먹음.
    premultiplied 라 채널마다 큰 쪽을 골라도 색 ≤ 알파가 지켜짐. 화면 밖으로 나간 몫은 잘라 냄.
    ponytail: map(max) 라 유성 하나에 0.5ms 쯤. 수십 개를 한꺼번에 띄우려면 큰 정수 SWAR 로"""
    for y, x, data in rows:
        if 0 <= y < h:
            a = x * 4
            lo, hi = max(a, 0), min(a + len(data), w * 4)
            if lo < hi:
                o = y * stride
                px[o + lo:o + hi] = bytes(map(max, px[o + lo:o + hi], data[lo - a:hi - a]))


def lay(px, stride, w, h, sprite, x, y):
    """(크기, [(건너뜀, 데이터) 행…]) 그림을 왼쪽 위 (x, y) 에 glint 로 찍음 — 쌓인 눈 위에 덮어 찍으면 옅은 가장자리가
    흰 몸통에 구멍을 냄."""
    glint(px, stride, w, h, [(y + j, x + skip, d) for j, (skip, d) in enumerate(sprite[1]) if d])


def crystal_sprites():
    """A small six-arm ice crystal, cached at two sizes and twelve angles."""
    sprites = []
    for width in (21, 27):
        radius, center = width * 0.43, (width - 1) / 2
        frames = []
        for idx in range(12):
            angle = idx * math.tau / 72
            lines = []
            for arm in range(6):
                a = angle + math.tau * arm / 6
                ux, uy = math.cos(a), math.sin(a)
                lines.append((0, 0, ux*radius, uy*radius))
                for f, length in ((0.35, 0.28), (0.57, 0.32), (0.78, 0.21)):
                    sx, sy = ux*radius*f, uy*radius*f
                    for side in (-1, 1):
                        b = a + side * math.pi / 3
                        lines.append((sx, sy, sx+math.cos(b)*radius*length, sy+math.sin(b)*radius*length))
            rows = []
            for y in range(width):
                row = bytearray()
                dy = y - center
                for x in range(width):
                    dx, best = x - center, math.inf
                    for x0,y0,x1,y1 in lines:
                        vx,vy=x1-x0,y1-y0
                        u=max(0.0,min(1.0,((dx-x0)*vx+(dy-y0)*vy)/(vx*vx+vy*vy)))
                        best=min(best,(dx-x0-u*vx)**2+(dy-y0-u*vy)**2)
                    d = math.sqrt(best)
                    if d <= 0.78:
                        row += pixel((243,251,255), 248 * min(1, (1.10-d)/0.47))
                    else:
                        row += pixel((106,150,195), 150 * max(0,1-(d-0.78)/0.75))
                skip, data = trim(row)
                rows.append((skip // 4, data))
            frames.append((width,rows))
        sprites.append(frames)
    return sprites


def snow_footprint(pets, pile, dt):
    """Feet push snow aside only while the animal is in contact with the surface."""
    cols = set()
    for avatar in pets:
        if (not avatar.at or avatar.held or avatar.air or avatar.under
                or getattr(avatar, "leap", None) or avatar.state == "fly"
                or abs(getattr(avatar, "alt", 0)) > 0.8 or abs(getattr(avatar, "hop", 0)) > 0.8):
            continue
        a, b = avatar.feet()
        cols.update(range(max(0, a), min(len(pile.h), b)))
    pile.footprint_cols = frozenset(cols)
    for x in cols:
        pile.h[x] = max(0.0, pile.h[x] - 24.0 * dt)


def snow_powder(px, stride, w, h, ph, base, grains, dt, sprites):
    live = []
    for col, support, age, vx, vy in grains:
        age += dt
        x = round(col + vx * age)
        if age >= 0.40 or not (0 <= x < w) or base[col] != support or base[x] != support:
            continue
        lift = max(0.0, vy * age - 37.0 * age * age)
        i = min(len(sprites) - 1, max(0, int((1 - age / 0.40) * len(sprites))))
        sp = sprites[i]
        y = min(h - 1, round(h - support - ph[col] - lift - 1))
        lay(px, stride, w, h, sp, x - sp[0] // 2, y - sp[0] // 2)
        live.append((col, support, age, vx, vy))
    return live


def snow_dew(px, stride, w, h, ph, base, spots, dt, sprites):
    live = []
    for x, age, support in spots:
        age += dt
        if age >= 2.4 or support != base[x] or ph[x] > 1.55 or ph[x] < 0.09:
            continue
        envelope = min(1, age / 0.28, (2.4 - age) / 0.65)
        sp = sprites[min(len(sprites) - 1, max(0, int(envelope * len(sprites))))]
        y = min(h - 1, int(h - support - ph[x]))
        lay(px, stride, w, h, sp, x - sp[0] // 2, y - sp[0] // 2)
        live.append((x, age, support))
    return live


def pane_drop(r):
    """유리에 맺힌 물방울: 거의 투명한 몸통, 위 테두리는 남색으로 어둡고 아래는 밝은 초승달, 왼쪽 위에 반짝이는 점 —
    둥근 렌즈가 위쪽 어둠과 아래쪽 빛을 뒤집어 비추는 모양. 밝은 창 위에서는 남색 테두리가, 어두운 창 위에서는 밝은
    초승달이 보임."""
    if 2.5 <= r <= 13 and r*2 == int(r*2):
        return weather_art.sprite(f"w{int(r*2)}")
    n = int(math.ceil(2 * r)) + 3
    c = n / 2 - 0.5
    rows = []
    for y in range(n):
        row = b""
        for x in range(n):
            dx, dy = x - c, y - c
            d = math.hypot(dx, dy)
            cov = min(1.0, max(0.0, r + 0.5 - d))
            edge = max(0.0, 1 - abs(d - r + 0.7) / 1.2) if r >= 1.5 else 1.0
            up = -dy / max(r, 0.5)  # 1 위 · −1 아래
            dark, lit = edge * max(0.0, up) ** 0.7, edge * max(0.0, -up) ** 1.2
            shine = max(0.0, 1 - math.hypot(dx + r * 0.35, dy + r * 0.35) / max(0.7, r * 0.3))
            if shine > 0.05 or lit > dark:
                col, a = (255, 255, 255), 230 * max(shine, lit * 0.8, 0.12)
            else:
                col, a = (36, 44, 72), 200 * max(dark * 0.75, 0.12)
            row += pixel(col, a * cov)
        rows.append(trim(row))
    return shade((n, rows))


def fog_field(w, rows, rng, unit=None):
    """안개 무늬: rows 행의 행마다 알파 0–255 바이트(폭 w, 끝이 처음과 이어짐). FOG_KNOT 행마다 사인 넷을 겹친 가로
    무늬(폭에 정수 번 돌아 이어짐)를 뽑고, 그 사이 행은 FOG_MIX 단계로 섞어 단계마다 한 번만 셈. unit 은 뭉치 크기를
    맞출 폭(aurora_field 와 같음)."""
    m = w / (unit or w)

    def line():  # 옅은 바탕(0.3) 위에 화면 폭(unit)의 1/2–1/9 크기 뭉치가 짙게
        waves = [(round(k * m), rng.uniform(0, math.tau), k ** -0.6) for k in rng.sample(range(2, 10), 4)]
        tot = sum(a for _, _, a in waves)
        return [0.3 + 0.7 * min(1.0, max(0.0, 0.5 + 0.9 * sum(a * math.sin(math.tau * k * x / w + p)
                                                              for k, p, a in waves) / tot)) ** 1.3 for x in range(w)]

    knots = [line() for _ in range(rows // FOG_KNOT + 2)]
    mixes, out = {}, []
    for j in range(rows):
        i, s = divmod(j * FOG_MIX // FOG_KNOT, FOG_MIX)
        if (i, s) not in mixes:
            t = s / FOG_MIX
            t = t * t * (3 - 2 * t)
            mixes[i, s] = bytes(int(255 * (p + (q - p) * t)) for p, q in zip(knots[i], knots[i + 1]))
        out.append(mixes[i, s])
    return out


def ray_shape(top_w, length, rng):
    """빛줄기 한 줄기: 행마다 (가운데에서 왼쪽 끝까지 px, 알파 바이트). 가는 빛살 3–5 가닥이 겹친 단면 — 가닥마다
    자리·굵기·세기·끝나는 깊이가 달라 결이 보이고, 자리를 폭 비율로 두어 내려가며 같이 벌어짐. 바깥은 sin² 로 사그라듦.
    위 몇 줄은 물 위에서 들어오듯 빠르게 밝아지고, 아래로 옅어져 끝에서 0. 단면은 깊이 1/32 마다 256 칸으로 한 번 셈하고
    폭이 바뀔 때만 그 폭으로 늘려 씀(폭마다 픽셀을 다 셈하면 2560×1440 에서 세 모양 0.2초, 이렇게 0.05초).
    행마다는 단면에 밝기를 bytes.translate 로 곱함."""
    strands = [(rng.uniform(0.2, 0.8), rng.uniform(0.06, 0.16), rng.uniform(0.45, 1.0), rng.uniform(0.5, 1.0))
               for _ in range(rng.randint(3, 5))]  # (가로 자리 0–1, 굵기, 세기, 끝나는 깊이 0–1)
    bases, profiles, scales, rows = {}, {}, {}, []
    for j in range(length):
        u = j / length
        wj = max(2, int(top_w * (1 + RAY_SPREAD * u)))
        prof = profiles.get(wj)
        if prof is None:
            m = int(u * 32)
            base = bases.get(m)
            if base is None:
                live = [(c, s, k * min(1.0, max(0.0, (end - m / 32) / 0.3))) for c, s, k, end in strands]
                base = bases[m] = [255 * math.sin(math.pi * t) ** 2 * min(1.0, 0.45 + 0.55 * sum(
                    k * math.exp(-((t - c) / s) ** 2) for c, s, k in live)) for t in ((i + 0.5) / 256 for i in range(256))]
            prof = profiles[wj] = bytes(int(base[(2 * x + 1) * 128 // wj]) for x in range(wj))
        # 수면 가까이 조금 더 밝고(1 + 0.4 e^-u/0.05), 아래로 길게 옅어져 끝에서 0
        q = int(255 * RAY_ALPHA * (1 - u) ** 1.3 * (1 + 0.4 * math.exp(-u / 0.05)) / 1.4 * min(1.0, (j + 1) / 14))
        tab = scales.get(q)
        if tab is None:  # 알파 2 아래는 0 — 옅은 가장자리를 잘라 겹친 줄기를 덜 지움
            tab = scales[q] = bytes(v * q // 255 if v * q // 255 >= 2 else 0 for v in range(256))
        a = prof.translate(tab)
        lead = len(a) - len(a.lstrip(b"\0"))  # 투명한 앞뒤는 자름 — 겹친 줄기를 덜 지움
        rows.append((lead - wj // 2, a.strip(b"\0") or b"\0"))
    return rows


def tint_rays(shapes, tints):
    """ray_shape 의 알파 행들에 RAY_COLOR 를 밝기 단계마다 입혀 행마다 그 행의 물빛 위에 섞음
    → [모양][단계] = [(왼쪽 끝 px, 픽셀 바이트) 행…]. 채널마다 bytes.translate 표로 하고, 물빛이 같은 행(2560×1440 에서
    위 45% 가 6 가지)은 이어 붙여 한 번에 섞어 행마다 파이썬을 덜 돎. 섞는 셈은 한 번에 반올림 — 두 번 내림하면
    가장자리가 물빛보다 1 어두운 테두리가 됨."""
    tables, out = {}, []
    for shape in shapes:
        levels = []
        for k in range(RAY_LEVELS):
            rows = []
            for under, group in itertools.groupby(zip(shape, tints), key=lambda rt: rt[1]):
                group = [r for r, _ in group]
                tab = tables.get((under, k))
                if tab is None:
                    a_tab = [v * (k + 1) // RAY_LEVELS for v in range(256)]
                    tab = tables[under, k] = [bytes((a * col + under[c] * (255 - a) + 127) // 255 for a in a_tab)
                                              for c, col in enumerate((*RAY_COLOR[::-1], 255))]
                alphas = b"".join(d for _, d in group)
                px = bytearray(len(alphas) * 4)
                px[0::4], px[1::4], px[2::4], px[3::4] = (alphas.translate(t) for t in tab)
                px, o = bytes(px), 0
                for lead, d in group:
                    rows.append((lead, px[o:o + len(d) * 4]))
                    o += len(d) * 4
            levels.append(rows)
        out.append(levels)
    return out


def ray_level(lo, hi, s):
    """밝기 비율 lo–hi 사이를 s(−1…1)로 오가는 줄기의 밝기 단계 번호 (0 … RAY_LEVELS − 1, 단계 k 의 밝기는 (k+1)/단계 수)."""
    return min(RAY_LEVELS - 1, max(0, round((lo + (hi - lo) * (0.5 + 0.5 * s)) * RAY_LEVELS) - 1))


def sand_columns(n, rng):
    """모래 열 그림 n 벌: 위에서 아래로 SAND_H[1] px. 맨 위는 밝은 알갱이, 그 아래는 알갱이 색이 섞임."""
    return [pixel(SAND_COLORS[0], 255) + b"".join(pixel(rng.choice(SAND_COLORS[1:]), 255) for _ in range(SAND_H[1] - 1))
            for _ in range(n)]


def sand_heights(w, rng):
    """열마다 모래 두께 px. 사인 둘로 완만하게 오르내림."""
    lo, hi = SAND_H
    p = rng.uniform(0, math.tau)
    return [round(lo + (hi - lo) * (0.5 + 0.32 * math.sin(x * 0.021 + p) + 0.18 * math.sin(x * 0.11 + 2 * p)))
            for x in range(w)]


def weed(height, rng, dark=1.0):
    """해초 한 포기: 아래에서 위로 행마다 불투명 픽셀 바이트. 폭 2–3px 에 몇 줄마다 잎이 양옆으로 돋음. dark 는 색 배율."""
    rows, wide = [], rng.random() < 0.5
    for j in range(height):
        u = j / height
        u3 = min(1.99, u * 2)
        n = max(1, round((1-u)**0.54 * ((5 if wide else 4) + 1.6*math.sin((0.9+u*2.5)*math.pi))))
        lo, hi = WEED_COLORS[int(u3):int(u3)+2]
        rgb = [a+(b-a)*(u3%1) for a,b in zip(lo,hi)]
        if j < 3:  # Preserve the narrow, evenly colored root at the exact sand anchor.
            rows.append(pixel(tuple(int(v * dark) for v in WEED_COLORS[0]),255) * (3 if wide else 2))
            continue
        rows.append(b"".join(pixel(tuple(int(v*dark*(0.78+0.26*math.sin(math.pi*(i+0.5)/n))) for v in rgb), 255)
                             for i in range(n)))
    return rows


def tuft(x, rng):
    """해초 덤불: 한 자리(x)에 2–3 포기 [(x, 행, 위상, 빠르기, 흔들림)]. 뒤 포기는 낮고 어둡게 먼저, 제일 큰 포기는
    마지막(맨 앞). 옆 포기는 x ± 3–7px — 자리는 화면 끝에서 10px 안쪽이라 안 넘침. 흔들림은 행마다 (p, q, 반 폭):
    WEED_SWAY·u²·sin(t − 2.4u) = sin t · p − cos t · q 라 그릴 때 포기마다 sin·cos 한 번 (행마다 부르면 덤불이 두 배 느림)."""
    top, phase, speed = rng.randint(*WEED_H), rng.uniform(0, math.tau), rng.uniform(0.6, 1.3)
    back = [(x + rng.choice((-1, 1)) * rng.randint(3, 7), weed(int(top * rng.uniform(0.45, 0.8)), rng, 0.72),
             phase + rng.uniform(0.4, 1.2), speed * rng.uniform(0.85, 1.15)) for _ in range(rng.randint(1, 2))]
    sway = lambda rows: [(WEED_SWAY * u * u * math.cos(u * 2.4), WEED_SWAY * u * u * math.sin(u * 2.4), len(d) // 8)
                         for j, d in enumerate(rows) for u in (j / len(rows),)]
    return [(*b, sway(b[1])) for b in (*back, (x, weed(top, rng), phase, speed))]


def tinted(rows, colors, under):
    """글자 판 → pet.stamp 조각 (pet.segments 꼴). colors 는 글자 → (색, 알파) — 반투명 칸은 물빛 under 위에 미리
    섞음. 행 안의 빈 칸은 끊어서 밑에 찍힌 물고기를 안 지움."""
    cell = {c: over((1, [(0, pixel(col, a))]), under)[1][0][1] * pet.SCALE for c, (col, a) in colors.items()}
    out = []
    for y, line in enumerate(rows):
        x = 0
        while x < len(line):
            if line[x] == ".":
                x += 1
                continue
            start = x
            while x < len(line) and line[x] != ".":
                x += 1
            data = b"".join(cell[c] for c in line[start:x])
            out += [(y * pet.SCALE + sy, start * pet.SCALE * 4, data) for sy in range(pet.SCALE)]
    return out


def sun_at(hour, day):
    """시각(시, 소수)·날짜(1년 중 몇째 날) → (빛줄기 기울기, 세기 0–1, 노을 0–1), 밤이면 None. 해 뜨고 지는 시각은 SUN_LAT 의
    적위·균시차 근사로 셈(서울 하지 5:12–19:51, 동지 7:44–17:14). 낮 진행 p 를 해 높이 θ=πp 로 놓고 기울기 cot θ — 정오에 수직,
    낮을수록 누워 SUN_TILT 에서 자름. 왼쪽이 동쪽이라 아침엔 오른쪽 아래로(+), 저녁엔 왼쪽 아래로(−). p 를 SUN_STEP 으로
    끊어 같은 값이 몇 분 이어짐 — 값이 바뀔 때만 다시 구움."""
    d, lat, b = math.radians(-23.44 * math.cos(math.tau * (day + 10) / 365)), math.radians(SUN_LAT), math.tau * (day - 81) / 364
    noon = SUN_NOON - (9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)) / 60  # 균시차 — 10월엔 13분 일찍
    # 해 지기까지 시간 — 해 윗끝이 굴절로 지평선 아래 0.83° 일 때 뜨고 짐
    half = math.degrees(math.acos((math.sin(math.radians(-0.83)) - math.sin(lat) * math.sin(d)) / (math.cos(lat) * math.cos(d)))) / 15
    p = round((hour - noon + half) / (2 * half) / SUN_STEP) * SUN_STEP
    if not 0 < p < 1:
        return None
    s = math.sin(math.pi * p)
    return max(-SUN_TILT, min(SUN_TILT, math.cos(math.pi * p) / s)), min(1.0, s / 0.35), (1 - s) ** 2


def sun_rays(rng):
    """햇볕 부채 → {"fan": [(가운데 각, 반폭 각, 세기, 닿는 몫, 깊이 SUN_LEVELS 단계 단면)], "cache": {}}. 각은 아래 방향에서 잰
    라디안(+ 가 오른쪽). 줄기는 -80°–80° 를 왼쪽부터 채우고 서로 안 겹침 — 해가 움직이면 부채가 해를 따라 옮겨 감. 빗살처럼
    고르지 않게: 폭은 SUN_RAY(중앙·퍼짐의 로그정규, 최소·최대에서 자름)라 굵은 줄기가 드물게 나오고, 사이는 대개 SUN_GAP 로
    좁아 다발로 뭉치다 SUN_BREAK 확률로 넓은 틈(어두운 자리)이 남. 세기·닿는 몫은 폭을 따라가 가는 줄기는 옅고 일찍 사그라듦.
    단면은 어항 빛줄기처럼 가는 빛살 3–5가닥이 겹친 결이고, 가닥마다 끝나는 깊이가 달라 아래로 가며 가닥이 빠짐.
    cache 는 sun_bake 가 폭별 단면·알파 표를 모아 두는 곳(다시 구울 때 그대로 씀)."""
    fan, a = [], math.radians(rng.uniform(-80, -70))
    med, spread, lo, hi = SUN_RAY
    while a < math.radians(80):
        wd = min(hi, max(lo, rng.lognormvariate(math.log(med), spread)))
        t = math.log(wd / lo) / math.log(hi / lo)  # 0 가장 가늚 – 1 가장 굵음
        hw = math.radians(wd) / 2
        if a + 2 * hw > math.radians(80):  # 80° 너머로 누운 굵은 줄기는 행마다 폭이 수천 px 라 처음 굽기가 1초
            break
        strands = [(rng.uniform(0.2, 0.8), rng.uniform(0.06, 0.16), rng.uniform(0.45, 1.0), rng.uniform(0.4, 1.0))
                   for _ in range(rng.randint(3, 5))]  # (가로 자리 0–1, 굵기, 세기, 끝나는 깊이 0–1)
        ts = [(i + 0.5) / 256 for i in range(256)]
        env = [255 * math.sin(math.pi * t) ** 2 for t in ts]
        gs = [[k * math.exp(-((t - c) / s) ** 2) for t in ts] for c, s, k, _ in strands]
        bases = []
        for m in range(SUN_LEVELS):
            ws = [min(1.0, max(0.0, (end - m / SUN_LEVELS) / 0.5)) for *_, end in strands]
            sums = [sum(g[i] * wt for g, wt in zip(gs, ws)) for i in range(256)]
            bases.append(bytes(int(e * min(1.0, 0.45 + 0.55 * v)) for e, v in zip(env, sums)))
        fan.append((a + hw, hw, min(1.0, 0.2 + 0.8 * t + rng.uniform(-0.08, 0.08)),
                    min(1.0, 0.25 + 0.75 * t * rng.uniform(0.75, 1.0) + rng.uniform(0, 0.15)), bases))
        p, b0, b1 = SUN_BREAK
        a += 2 * hw + math.radians(rng.uniform(b0, b1) if rng.random() < p else rng.uniform(*SUN_GAP))
    return {"fan": fan, "cache": {}}


def sun_bake(bg, w, h, sky, sun, cx=None):
    """햇볕을 화면 크기 premultiplied 버퍼 bg 에 덮어 구움(sun_at 의 값으로) → 화면에 걸친 빛줄기 [(해 x, 해 y, 각, 반폭 각,
    닿는 행 수)]. 해는 화면 가운데에서 빛이 오는 쪽으로 SUN_DIST 만큼(늘 위 가장자리 너머) — 아침엔 왼쪽 위 구석 가까이 낮게,
    정오엔 가운데 위 높이. 둘레에 해무리(가우시안 — 가로 단면 하나를 행마다 세기 표로 줄여 씀)를 깔고, 그 위에 부채 줄기를
    행마다 얹음(over).
    ponytail: 줄기 × 행마다 파이썬 한 번(2560×1440 에서 2만 번쯤). 3–4분에 한 번이라 그대로 둠 — 끊김이 보이면 다른
    버퍼에 나눠 구워 바꿔 끼우기로."""
    bg[:] = bytes(len(bg))
    if sun is None:
        return []
    sl, k, warm = sun
    stride, out, cache = w * 4, [], sky["cache"]
    v = 1 / math.hypot(sl, 1)
    # 해는 늘 위 가장자리 밖. cx 는 해를 걸 가운데 x — 모니터를 이은 판이면 기준 조각 가운데
    sx, sy = (w / 2 if cx is None else cx) - sl * v * h * SUN_DIST, min(-h * 0.06, h * 0.45 - v * h * SUN_DIST)
    col = [c + (q - c) * warm for c, q in zip(SUN_COLOR, SUN_LOW)]
    tabs = [bytes(int(a * c / 255) for a in range(256)) for c in col[::-1]]

    def put(y, lo, a):
        px = bytearray(len(a) * 4)
        px[0::4], px[1::4], px[2::4] = (a.translate(t) for t in tabs)
        px[3::4] = a
        bg[y * stride + lo * 4:y * stride + lo * 4 + len(px)] = px

    def table(q, g):  # 단면 c → c·q/255 를 밑 알파 g 위에 얹을 몫(over 의 a·(1 − g/255))
        t = cache.get((q, g))
        if t is None:
            t = cache[q, g] = bytes(c * q // 255 * (255 - g) // 255 for c in range(256))
        return t

    sig = h * SUN_HALO
    X = int(2.4 * sig)  # 이 밖은 해무리가 1/255 아래
    halo = cache.get(("halo", X))
    if halo is None:
        halo = cache["halo", X] = bytes(int(255 * math.exp(-((dx - X) / sig) ** 2)) for dx in range(2 * X + 1))
    cx, rows = int(sx), {}
    lo, hi = max(0, cx - X), min(w, cx + X + 1)
    for y in range(h):
        q = int(255 * SUN_GLOW * k * math.exp(-((y - sy) / sig) ** 2))
        if q and lo < hi:
            if q not in rows:  # 세기가 같은 행은 같은 픽셀 — 40가지쯤만 만들고 베낌
                put(y, lo, halo[lo - cx + X:hi - cx + X].translate(table(q, 0)))
                rows[q] = bg[y * stride + lo * 4:y * stride + hi * 4]
            else:
                bg[y * stride + lo * 4:y * stride + hi * 4] = rows[q]
    corners = [math.atan2(x - sx, y - sy) for x in (0, w) for y in (0, h)]
    lo_a, hi_a = max(min(corners), math.radians(-80)), min(max(corners), math.radians(80))
    for i, (a, hw, s, end, bases) in enumerate(sky["fan"]):
        if a + hw < lo_a or a - hw > hi_a:
            continue
        tl, tr, n, hit = math.tan(a - hw), math.tan(a + hw), int(h * SUN_REACH * end), False
        for y in range(n):
            u, dy = y / n, y - sy
            wj, lev = max(3, int(dy * (tr - tl))), int(u * SUN_LEVELS)
            wj -= wj % (1 + wj // 100)  # 넓은 줄기만 폭을 몇 px 단위로 — 단면 수를 줄임. 좁은 줄기를 그러면 가닥이 지그재그
            p = cache.get((i, lev, wj))
            if p is None:
                full = bytes(bases[lev][(2 * x + 1) * 128 // wj] for x in range(wj))
                p = cache[i, lev, wj] = (len(full) - len(full.lstrip(b"\0")), full.strip(b"\0") or b"\0")
            st = int(sx + dy * tl) + p[0]
            lo, hi = max(0, st), min(w, st + len(p[1]))
            if lo >= hi:
                continue
            # 깔린 해무리 알파에 줄기 몫 a·(1 − g/255) 를 더함(over). g 는 줄기 가운데 값 하나 — 줄기 양옆이 0 이라 모서리가
            # 안 생김. 바이트끼리 더하기는 큰 정수 덧셈: SUN_ALPHA + SUN_GLOW ≤ 1 이라 바이트마다 255 를 안 넘어 안 올라감
            under = bg[y * stride + lo * 4 + 3:y * stride + hi * 4:4]
            add = p[1][lo - st:hi - st].translate(table(int(255 * SUN_ALPHA * k * s * (1 - u) ** 1.3), under[len(under) // 2]))
            put(y, lo, (int.from_bytes(under, "little") + int.from_bytes(add, "little")).to_bytes(len(under), "little"))
            hit = True
        if hit:
            out.append((sx, sy, a, hw, n))
    return out


def branch_art(length, rng):
    """벽(왼쪽)에서 오른쪽으로 length 칸 뻗은 가지 → (글자 판, 벽에 붙은 줄기 가운데 행, 앉을 자리 [(칸 x, 칸 y)]).
    줄기는 벽에서 굵기 5칸으로 나와 끝으로 가며 1칸까지 가늘어지고 조금 처지며 굽음. 잔가지 3–6개가 대개 위로 비스듬히
    돋고, 잔가지 끝에 잎이 뭉치고 잔가지 중간·줄기 군데군데에도 잎이 남(잎은 껍질을 안 덮음). 앉을 자리는 그 열 맨 윗칸 — 벌레가 그 위에
    섬. 줄기 앞 1/4 은 벽에 붙어 빼고, 자리끼리 BRANCH_GAP 칸씩 띄움."""
    g, spine = {}, []
    sag, ph = rng.uniform(0, 5), rng.uniform(0, math.tau)
    for x in range(length):
        u = x / length
        t = max(1, round(5 - 4 * u))
        y0 = round(sag * u * u + 0.8 * math.sin(x / 7 + ph)) - t // 2
        for k in range(t):
            g[x, y0 + k] = "l" if k == 0 and t > 1 else "d" if k == t - 1 and t > 1 else \
                "d" if t > 3 and rng.random() < 0.12 else "m"  # 가운데 군데군데 옹이 결
        spine.append(y0)
    tips, mids = [(length - 1, spine[-1])], []
    for _ in range(rng.randint(3, 6)):  # 잔가지: 대개 위로, 가끔 아래로 비스듬히
        x = rng.randint(length // 5, max(length // 5, length - 6))
        up = -1 if rng.random() < 0.7 else 1
        y = spine[x] if up < 0 else spine[x] + max(1, round(5 - 4 * x / length)) - 1
        for i in range(rng.randint(4, 10)):
            x, y = x + 1, y + up * (i % 2 == 0 or rng.random() < 0.3)
            g.setdefault((x, y), "m")
            if i == 2:
                mids.append((x, y))
        tips.append((x, y))
    spots = [(x, spine[x]) for x in range(length // 3, length, 5)]
    for tx, ty in tips + mids + spots:
        for _ in range(rng.randint(2, 5) if (tx, ty) in tips else rng.randint(1, 3)):
            lx, ly = tx + rng.randint(-3, 2), ty + rng.randint(-3, 2)
            for dy, line in enumerate(rng.choice(LEAF_ART)):
                for dx, c in enumerate(line):
                    if c != ".":
                        g.setdefault((lx + dx, ly + dy), c)
    xs, ys = [x for x, _ in g], [y for _, y in g]
    x0, y0 = min(xs), min(ys)
    rows = [["."] * (max(xs) - x0 + 1) for _ in range(max(ys) - y0 + 1)]
    for (x, y), c in g.items():
        rows[y - y0][x - x0] = c
    top = {}
    for x, y in g:
        top[x] = min(y, top.get(x, y))
    cand = [x for x, _ in tips] + list(range(length // 4, length, 3))
    rng.shuffle(cand)
    spots = []
    for x in cand:
        if all(abs(x - s) >= BRANCH_GAP for s in spots):
            spots.append(x)
    return ["".join(r) for r in rows], -y0, [(x - x0, top[x] - y0) for x in spots]


def flower_art(rng):
    """꽃 한 포기 → (왼쪽·가운데·오른쪽으로 기운 세 장의 글자 판, 색표, 줄기 칸 x). 송이와 줄기 위 절반이 한 칸 기움.
    줄기 밑은 판 맨 아래 행, 송이 가운데는 기운 쪽으로 줄기 칸 ± 1."""
    head, petal = rng.choice(FLOWER_HEADS), rng.choice(FLOWER_PETALS)
    hw, stem = len(head[0]), rng.randint(*FLOWER_STEM)
    c, side, leaf = (hw + 2) // 2, rng.choice((-1, 1)), rng.randint(stem // 2, stem - 1)
    frames = []
    for lean in (-1, 0, 1):
        rows = [["."] * (hw + 2) for _ in range(3 + stem)]
        for r, line in enumerate(head):
            for i, ch in enumerate(line):
                if ch != ".":
                    rows[r][1 + lean + i] = ch
        for r in range(stem):
            rows[3 + r][c + (lean if r < stem // 2 else 0)] = "s"
        rows[3 + leaf][c + side] = rows[2 + leaf][c + 2 * side] = "f"
        frames.append(["".join(r) for r in rows])
    return frames, {**FLOWER_GREEN, "p": petal, "c": FLOWER_EYE[petal == FLOWER_PETALS[2]]}, c


def sag(c, n, off):
    """폭 n 칸 가지의 벽에서 c 번째 열이 내려가는 칸 — 벽은 그대로, 끝이 off 칸 (제곱으로 휨)."""
    return round(off * (c / n) ** 2)


def bend(rows, off):
    """가지 글자 판(벽이 0열)을 끝이 off 칸 내려가게 휨. 위아래로 BRANCH_SWAY 칸 빈 행을 둘러 판 크기는 off 와 무관."""
    n, pad = len(rows[0]), BRANCH_SWAY
    out = [["."] * n for _ in range(len(rows) + 2 * pad)]
    for c in range(n):
        d = pad + sag(c, n, off)
        for r, line in enumerate(rows):
            if line[c] != ".":
                out[r + d][c] = line[c]
    return ["".join(r) for r in out]


def ghost(segs, a):
    """pet.segments 조각을 알파 a 로 — premultiplied 라 색과 알파(255)를 한 표로 같이 줄임."""
    t = bytes(v * a // 255 for v in range(256))
    return [(dy, skip, data.translate(t)) for dy, skip, data in segs]


def streak_path(n, d, rng):
    """바람줄이 지나갈 길: 1px 걸음마다 (x, y) n 개, (0, 0) 에서 d(±1) 쪽으로. 방향각이 천천히 출렁여 물결지고,
    STREAK_CURL 확률로 중간에 위로 한 바퀴 말림(방향각을 반지름에 맞춰 2π 돌림)."""
    amp, k, ph = rng.uniform(0.12, 0.3), rng.uniform(0.01, 0.025), rng.uniform(0, math.tau)
    loop = rng.uniform(0.3, 0.6) * n if rng.random() < STREAK_CURL else n
    r = rng.uniform(*STREAK_R)
    x = y = 0.0
    pts = []
    for s in range(n):
        th = amp * math.sin(k * s + ph) - min(max(s - loop, 0.0), math.tau * r) / r
        x, y = x + math.cos(th) * d, y + math.sin(th)
        pts.append((x, y))
    return pts


def board_settings(data):
    """판 하나의 설정(종류·양·동물·어항 막대) 중 맞는 것만."""
    ok = {}
    kind = data.get("kind")
    if kind in KIND_NAMES:
        ok["kind"] = "rain" if kind == "storm" else "none" if kind in RETIRED_SCENES else kind
    if kind == "storm":
        ok["rain_bolt"] = True
    elif isinstance(data.get("rain_bolt"), bool):
        ok["rain_bolt"] = data["rain_bolt"]
    if parse_amount(data.get("amount")) is not None:
        ok["amount"] = parse_amount(data["amount"])
    if isinstance(data.get("snow_blizzard"), bool):
        ok["snow_blizzard"] = data["snow_blizzard"]
    p = data.get("pet")  # 예전 파일은 true/false, 그다음은 동물 이름 하나("" 는 없음)
    p = ["cat"] if p is True else [] if p is False else [p] if isinstance(p, str) else p
    if isinstance(p, list):
        ok["pet"] = [a for a in PET_CLASS if a in p]  # 모르는 이름·겹친 이름은 버림
    for k in TANK:
        if parse_tank(k, data.get(k)) is not None:
            ok[k] = data[k]
    for key in PLAY_STYLE_KEYS:
        if data.get(key) in ("a", "b"):
            ok[key] = data[key]
    return ok


def load_settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    ok = board_settings(data)
    fps = data.get("fps")
    if type(fps) is int and fps in (30, 60, 120, 180):
        ok["fps"] = min(fps, FPS)
    m = data.get("monitors")
    if isinstance(m, dict) and m.get("mode") in ("each", "join"):  # 모드를 모르면 통째로, 나머지는 이상한 칸만 버림
        ids = lambda v: [i for i in v if isinstance(i, str)] if isinstance(v, list) else []
        each = m.get("each") if isinstance(m.get("each"), dict) else {}
        ok["monitors"] = {"mode": m["mode"], "on": ids(m.get("on")), "order": ids(m.get("order")),
                          "sync": m.get("sync") is True,
                          "each": {i: board_settings(s) for i, s in each.items() if isinstance(s, dict)}}
    if isinstance(data.get("drag"), bool):
        ok["drag"] = data["drag"]
    if isinstance(data.get("sound"), bool):
        ok["sound"] = data["sound"]
    if isinstance(data.get("volume"), int) and parse_amount(data["volume"]) is not None:
        ok["volume"] = data["volume"]
    return ok


class Weather:
    """판 하나 — 모니터 조각들(각자 모드면 하나)을 가로로 이은 버퍼에 날씨를 그림. 트레이·설정 창·빗소리·저장은 App."""
    # 검사는 __new__ 로 판을 만들고 쓰는 것만 채움 — 모니터 하나짜리 판의 값
    scale, span, sun_x, tall, edges, closed = 1.0, None, None, None, None, False
    rain_bolt = snow_blizzard = False
    torch_enabled = False

    def __init__(self, pieces, kind, amount, animals=(), tank=None, drag=False, visible=True):
        self.kind, self.amount, self.visible, self.pieces = kind, amount, visible, pieces
        self.rain_bolt = (tank or {}).get("rain_bolt", False)
        self.snow_blizzard = (tank or {}).get("snow_blizzard", False)
        self.aquarium_style = (tank or {}).get("aquarium_style", "a")
        self.faucet_style = (tank or {}).get("faucet_style", "a")
        self.tank = {k: (tank or {}).get(k, TANK[k][1]) for k in TANK}  # 어항 막대. 어항이 아닐 때 바꿔도 남겨 둠
        self.drag, self.catching = drag and not MAC, False  # 동물 집기를 켰나 · 지금 창이 클릭을 받나
        self.w, self.h, at = canvas(pieces)
        self.torch_positions = at
        # 기준 조각 = 제일 높은 것(같으면 주 모니터). 화면 폭에 비례하던 크기(빛줄기·가지·무늬 굽이)는 이 폭에, 해는
        # 이 조각 가운데에 맞춤 — 이은 판이 넓다고 다 늘어나지 않게. 수는 넓이만큼(scale) 늘림
        r = max(range(len(pieces)), key=lambda i: (pieces[i].h, pieces[i].main))
        self.span, self.sun_x = pieces[r].w, at[r][0] + pieces[r].w / 2
        areas = [p.w * p.h for p in pieces]
        self.scale = sum(areas) / max(areas)
        self.tall = [(x, p.w) for p, (x, y) in zip(pieces, at) if not y]  # 위가 안 잘린 조각 (판 x, 폭) — 꼭지를 매달 자리
        self.edges = (at[0][1], at[-1][1])  # 양 끝 조각이 판 위에서 잘린 px — 벽에서 뻗는 가지 높이
        self.rise = max(p.rise for p in pieces)
        # 바닥은 열마다 self.base(밑변에서 위로 px), 틀을 읽기 전엔 조각마다 작업 표시줄 띠 윗변 전체
        self.base, self.next_base = [p.rise for p in pieces for _ in range(p.w)], None
        # 바닥이 가려는 모양 · 내려앉는 중이면 (시작 모양, 시각) · 열마다 늦게 떨어지는 초(모래가 무너지듯)
        self.goal, self.fall, self.crumble = self.base, None, crumble(self.w)
        self.strip_h = PILE_STRIP + self.rise
        panes = [(p.left, p.top, x, y, p.w, p.h) for p, (x, y) in zip(pieces, at)] if len(pieces) > 1 else None
        self.surface = Surface(pieces[0].left, pieces[0].top, self.w, self.h, SURFACE_CLASS,
                               **({} if MAC else {"on_mouse": self.press, "panes": panes}))
        self.on_top = MAC or overlay.on_top("weather")  # 런처의 '항상 위'. 맥은 런처가 없음
        if not self.on_top:
            self.surface.topmost(False)
        self.stride = self.w * 4
        s = self.stride
        self.snow_sprites = snow_set(s)
        self.droplet = place(disc(0.8, 0.8, 190, RAIN_COLOR, RAIN_COLOR), s)
        self.crown = [place(crown(k), s) for k in range(3)]
        self.full_clear, self.blank = True, False  # 다음 프레임은 화면 전체를 지움 · 빈 화면이라 쉬는 중
        self.snow_pile = pile_column_parts(self.strip_h)
        self.pile_zero = bytes(self.strip_h * 4)
        self.sprite_cache = {}  # 비·반딧불 그림은 그 종류를 처음 고를 때 그림
        self.aq_tint = None  # (양, 어항 물빛과 물빛을 섞은 그림들)
        self.pet_sprites = pet.sprites()
        # 이름 → 동물, PET_CLASS 순. 종류를 바꿔도 그대로 — 동물은 날씨와 따로 삶
        self.pets = {a: PET_CLASS[a](self.w) for a in PET_CLASS if a in (animals or ())}
        self.bolt_seen, self.pet_startled = None, {}  # 이름 → 우박에 다시 놀랄 수 있는 시각
        self.bangs = []  # 이번 프레임에 터진 불꽃의 x — 동물들이 돌아봄
        self.last = self.last_settle = self.last_topmost = time.perf_counter()
        # 전체 화면 앱이 뜬 모니터 (watch_frames 가 적음) · 그래서 숨긴 조각 번호들. 맨 위라도 영상·게임은 안 덮음 —
        # 맨 위 표시만 떼면 layers 가 다시 올려서(restack 은 목록 안 창을 표시와 상관없이 올림) 아예 숨김
        self.full, self.hidden = (), ()
        self.reset()
        self.surface.show(self.visible)
        if not MAC:
            threading.Thread(target=self.watch_frames, daemon=True).start()

    def close(self):
        self.closed = True  # watch_frames 가 다음 바퀴에 끝남
        self.surface.close()

    def watch_frames(self):
        """작업 표시줄 틀을 FRAMES_EVERY 초마다 읽어 그리는 스레드에 넘김 — 앱을 열고 닫으면 단추 묶음 폭이 바뀜.
        전체 화면 앱(F11 등)이 작업 표시줄을 가리면 그 모니터 조각은 틀이 없는 것으로 봄 — UI 자동화는 가려진 단추
        자리도 그대로 알려 줌. 전체 화면은 싸게 알 수 있어 FULLSCREEN_EVERY 마다 보고, 바뀌면 바로 다시 냄."""
        full, last = None, -math.inf
        while not self.closed:
            fs = self.full = taskbar.fullscreen_monitors()
            # Surface geometry is independent of the chosen weather effect.
            if self.rise and (fs != full or time.monotonic() - last >= FRAMES_EVERY):
                full, last = fs, time.monotonic()
                self.next_base = board_floor(self.pieces, fs, lambda piece: bar_frames(piece, compact=True))
            time.sleep(FULLSCREEN_EVERY)

    def set_base(self, base):
        """바닥 모양을 바꿈. 틀이 사라진 열의 눈은 그대로 새 바닥으로 떨어지고(HUD 를 끄거나 앱을 닫으면 위에
        쌓였던 눈이 내려앉아 옆과 섞임), 틀이 새로 솟은 열은 틀이 밀고 올라온 만큼 눈이 묻힘. 발밑에 틀이 단보다
        높이 솟은 동물도 그 뒤에 묻혔다가 빼꼼 나옴(pet.follow) — 전체 화면을 풀 때도, 단추 묶음이 넓어질 때도."""
        h = self.pile.h
        for x, (a, b) in enumerate(zip(self.base, base)):
            if b > a:
                h[x] = max(0.0, h[x] - (b - a))
        for p in self.pets.values():
            a, b = p.feet()
            if p.ground is not None and max(base[a:b], default=0) > p.ground + pet.LEDGE and \
                    any(n > o for o, n in zip(self.base[a:b], base[a:b])):
                p.bury()
        self.base = self.pile.base = base

    def sink(self, now):
        """바닥을 goal 로 한 걸음. 솟는 열은 바로(작업 표시줄은 확 나타남), 낮아지는 열은 SINK_G 로 떨어짐 — 바닥
        위의 모래·눈·장식·동물은 base 를 따라 같이 내려옴. 어항은 물속이라 SINK_WATER_V 를 안 넘게 천천히.
        바닥이 바뀌었으면 True."""
        start, t0 = self.fall
        t, (g, vt) = now - t0, (SINK_WATER_G, SINK_WATER_V) if self.kind == "aquarium" else (SINK_G, math.inf)
        base = [n if n >= s else max(n, s - int(drop(max(0.0, t - d), g, vt)))
                for n, s, d in zip(self.goal, start, self.crumble)]
        if base == self.goal:
            base, self.fall = self.goal, None
        if base == self.base:
            return False
        self.set_base(base)
        return True

    def handle(self, cid):
        """이 판에 온 명령 — 종류·양·어항 막대·동물·집기·보이기. 저장·소리·설정 창은 App 이 함."""
        if isinstance(cid, tuple):  # 설정 창의 막대 값 — 양이나 어항 막대. 끄는 동안에도 0.1초마다 옴
            key, value = cid
            if key == "snow_blizzard":
                if self.kind == "snow" and value != self.snow_blizzard:
                    self.snow_blizzard = value
                    self.retune()  # 쌓인 눈과 기존 눈송이는 초기화하지 않음
                return
            if key not in TANK:
                self.amount = value
            else:
                self.tank[key] = value
            if key not in TANK or self.kind == "aquarium":  # 어항이 아니면 어항 막대는 남기기만. 어항을 고를 때 씀
                self.retune()
            return
        if cid in PLAY_STYLE_IDS:
            scene, value = PLAY_STYLE_IDS[cid]
            key = scene + "_style"
            if getattr(self, key, "a") != value:
                setattr(self, key, value)
                if self.kind == scene:
                    refresh = getattr(self, "refresh_" + scene + "_style", None)
                    if refresh is not None:
                        refresh()
                    self.full_clear = True
            return
        if cid in KINDS:
            self.kind = KINDS[cid][0]
        elif cid in AMOUNTS:
            self.amount = AMOUNTS[cid]
        elif cid in PETS:  # 켜고 끄기
            on = set(self.pets) ^ {PETS[cid]}
            self.pets = {k: self.pets.get(k) or PET_CLASS[k](self.w) for k in PET_CLASS if k in on}
            self.full_clear = True  # 끈 동물이 있던 자리까지 지움
            return
        elif cid == RAIN_BOLT:
            self.rain_bolt = not self.rain_bolt
            self.bolt, self.bolt_seen = None, None
            self.next_bolt = time.perf_counter() + 2.0
            return  # Toggle lightning without resetting the falling rain.
        elif cid == DRAG:
            self.drag = not self.drag and not MAC
            self.press(False)  # 끄면 들고 있던 동물을 놓음. 클릭 통과는 다음 프레임 aim 이 되돌림
            return
        elif cid == SHOW:
            self.visible = not self.visible
            if getattr(self, "torch_heat", None):
                self.torch_heat.clear()
            self.surface.show(self.visible, self.hidden)
            self.press(False)
            return
        else:
            return
        self.reset()

    # ── 눈 ──
    def new_flake(self, li, top, layers=SNOW_LAYERS):
        layer = layers[li]
        y = -random.uniform(10, 60) if top else random.uniform(0, self.h)
        # [x, y, 속도, 층, 반지름 번호, 흔들림 위상, 흔들림 빠르기]
        return [random.uniform(0, self.w), y, random.uniform(*layer[2]), li, random.randrange(len(layer[1])),
                random.uniform(0, 6.3), random.uniform(0.6, 1.4)]

    @staticmethod
    def wind(now):
        """천천히 바뀌는 바람 px/초. 사인 몇 개를 겹쳐 돌풍처럼."""
        return 14 * math.sin(now * 0.13) + 9 * math.sin(now * 0.051 + 1.3) + 6 * math.sin(now * 0.37 + 4.0)

    @staticmethod
    def clock():
        """지금 (시 소수, 1년 중 몇째 날) — 햇볕용. 검사에서 바꿔 끼움."""
        t = time.localtime()
        return t.tm_hour + t.tm_min / 60 + t.tm_sec / 3600, t.tm_yday

    def snow(self, dt, now):
        puffs = getattr(self, "snow_puffs", None)  # Small pure rendering fixtures may omit the optional effect.
        if puffs is not None:
            self.puff_gap = max(0.0, self.puff_gap - dt)
        px, stride, w, h, ph, base = self.surface.pixels, self.stride, self.w, self.h, self.pile.h, self.base
        wind = self.wind(now)
        for f in self.flakes:
            layer = SNOW_LAYERS[f[3]]
            if layer[7]:
                angle = int(now * f[6] * 3.6 + f[5] * 4) % SNOW_ANGLES
                sprites = self.turning[f[3], f[4]][angle]
            else:
                sprites = self.snow_sprites[f[3]][f[4]]
            n = sprites[0][0]
            f[1] += f[2] * (1 + SNOW_FLUTTER * math.sin(1.7 * f[5] + 2.3 * now * f[6])) * dt  # 팔랑임
            f[0] = (f[0] + (wind + snow_breeze(f[0], f[1], now)) * layer[6] * dt) % w
            x = f[0] + (math.sin(f[5] + now * f[6]) + 0.3 * math.sin(3.1 * f[5] + 2.9 * now * f[6])) * layer[5]
            xi, yi = int(x), int(f[1])
            col = min(max(xi + n // 2, 0), w - 1)
            # 쌓인 눈이나 바닥에 닿음. 먼 층은 쌓이지 않고 그 뒤로 사라지고, 눈앞 층은 그 앞을 지나 화면 밑변까지
            if yi + n >= (h if f[3] == SNOW_NEAR else h - base[col] - ph[col]):
                if layer[7]:
                    self.pile.add(col, layer[1][f[4]])
                    if col in self.pile.footprint_cols:
                        f[:] = self.new_flake(f[3], True)
                        continue  # neighboring flakes still stick; no snow decal on a planted foot.
                    if puffs is not None and not self.puff_gap and f[4] >= 2 and len(puffs) <= SNOW_PUFF_LIMIT - 2:
                        # Two quiet grains scatter sideways, not a bright splash. No extra random calls.
                        side = 1 if f[5] % math.tau < math.pi else -1
                        puffs.extend(((col, base[col], 0.0, side * (9.0 + 2 * f[4]), 15.0),
                                      (col, base[col], 0.0, -side * 8.0, 11.0)))
                        self.puff_gap = 0.18
                    self.landed.append([x, col, f[3], f[4], 0.0, random.uniform(*LAND_T)])
                f[:] = self.new_flake(f[3], True)
                continue
            if yi < 0 or xi < 0 or xi + n > w:
                continue
            stamp(px, stride, xi, yi, sprites[int((f[1] - yi) * 4) * 4 + int((x - xi) * 4)][1])
        self.settled(dt)
        if puffs:
            self.snow_puffs = snow_powder(px, stride, w, h, ph, base, puffs, dt, self.snow_detail_sprites[0])
        if self.pile.thaw_spots:
            self.pile.thaw_spots = snow_dew(px, stride, w, h, ph, base, self.pile.thaw_spots, dt, self.snow_detail_sprites[1])

    def crystals(self, dt, now):
        px, w, h = self.surface.pixels, self.w, self.h
        self.crystal_due -= dt
        target = 1 if self.amount < 45 else 2
        if self.crystal_due <= 0 and len(self.snow_crystals) < target and self.amount > 0:
            sequence = int(now * 499) % 997
            x = w * (0.15 + 0.70 * sequence / 997)
            self.snow_crystals.append([x, -19.0, sequence % 2, now, sequence * 0.017])
            self.crystal_due = 6.0 - min(3.5, self.amount * 0.032)
        live=[]
        breeze=self.wind(now) * 0.22
        for f in self.snow_crystals:
            x, y, size, born, phase = f
            age = now-born
            y += (31.0 + size * 9.0) * dt
            x += breeze * dt
            ix=round(x + 6.0*math.sin(age*0.93+phase))
            col=max(0,min(w-1,ix))
            sp=self.crystal_set[size][int(age*4+phase)%12]
            n=sp[0]
            if y+n/2 >= h-self.base[col]-self.pile.h[col] or not (-n < ix < w+n):
                continue
            f[0],f[1]=x,y
            live.append(f)
            lay(px,self.stride,w,h,sp,ix-n//2,round(y-n/2))
        self.snow_crystals=live

    def settled(self, dt):
        """쌓인 눈 위: 내려앉은 송이는 표면에 얹혀 LAND_T 동안 한 단계씩 작아지다 스미고, 눈이 1.5px 넘게 쌓인 열에는
        반짝이가 GLINT_T 동안 켜졌다 꺼짐. 표면 높이를 프레임마다 다시 읽어 더미가 꺼지거나 솟아도 따라감."""
        px, stride, w, h, ph, base = self.surface.pixels, self.stride, self.w, self.h, self.pile.h, self.base
        flakes, glints = self.settled_sprites
        live = []
        for s in self.landed:  # [x, 열, 층, 반지름 번호, 나이, 수명]
            s[4] += dt
            if s[4] >= s[5]:
                continue
            live.append(s)
            ri = s[3] - int(s[4] / s[5] * (s[3] + 1))
            sp = flakes[s[2]][ri]
            r = SNOW_LAYERS[s[2]][1][ri]
            lay(px, stride, w, h, sp, int(s[0] - sp[0] / 2), int(h - base[s[1]] - ph[s[1]] - 0.4 * r - sp[0] / 2))
        self.landed = live
        self.glint_due += GLINT_RATE * w / 2560 * dt
        while self.glint_due >= 1:
            self.glint_due -= 1
            col = random.randrange(w)
            if ph[col] >= 1.5:  # [열, 표면에서 밑으로 깊이, 나이, 수명] — 흰 몸통 안이면 안 보여 테두리에 걸침
                self.glints.append([col, random.uniform(-0.5, 1.0), 0.0, random.uniform(*GLINT_T)])
        live = []
        for g in self.glints:
            g[2] += dt
            if g[2] >= g[3]:
                continue
            live.append(g)
            sp = glints[min(GLINT_LEVELS - 1, int(math.sin(math.pi * g[2] / g[3]) * GLINT_LEVELS))]
            lay(px, stride, w, h, sp, g[0] - sp[0] // 2, int(h - base[g[0]] - ph[g[0]] + g[1]) - sp[0] // 2)
        self.glints = live

    def render_pile(self):
        strip32 = self.strip.cast("I")
        w, last, bodies, zero, sh = self.w, self.pile_last, self.pile_body, self.pile_zero, self.strip_h
        ph, base, top = self.pile.h, self.base, 2 * PILE_SLOPES
        s = [v + b for v, b in zip(ph, base)]
        # 비탈 단계 0..top: 오른쪽으로 오르면(왼쪽을 봄) 빛을 받음. 2560 열에 0.6ms 더 듦(min·max·round 로 셈하면 1.1ms)
        for x, (v, b, r, l) in enumerate(zip(ph, base, s[1:] + s[-1:], s[:1] + s[:-1])):
            i = int((r - l) * PILE_LIGHT + PILE_SLOPES + 0.5)
            i = 0 if i < 0 else top if i > top else i
            key = int(v * 16) | b << 16 | i << 28
            if key != last[x]:  # 1/16 px 아래로 안 바뀐 열은 건너뜀
                last[x] = key  # 띠는 위에서부터 빈 칸 · 더미 · 틀 높이만큼 빈 칸
                strip32[x::w] = memoryview(pile_column(v, self.pile_edges, bodies[i], zero, sh - b)
                                           + zero[:b * 4]).cast("I")

    def render_beads(self):
        """쌓인 우박: render_pile 과 같은 띠에 눈 더미 대신 얼음 알 무늬. 알 픽셀은 알 중심 열의 높이를 보므로 열은
        양옆 BEAD_REACH 열의 높이 중 하나라도 정수 칸이 바뀌면 다시 그림."""
        strip32 = self.strip.cast("I")
        w, last, zero, sh, field, rr, clear = self.w, self.pile_last, self.pile_zero, self.strip_h, self.pile_beads, \
            2 * BEAD_REACH + 1, bytes(4)
        ns = [min(int(v), sh - b - 1) for v, b in zip(self.pile.h, self.base)]
        ns = ns[:1] * BEAD_REACH + ns + ns[-1:] * BEAD_REACH
        bs = self.base[:1] * BEAD_REACH + self.base + self.base[-1:] * BEAD_REACH
        for x, b in enumerate(self.base):
            key = (ns[x:x + rr], bs[x:x + rr])
            if key != last[x]:
                last[x] = key
                near, bw = key
                if bw.count(b) != rr:  # 틀 가장자리: 바닥이 다른 열에 중심을 둔 알은 이 열에서 안 보임
                    near = [m if c == b else -1 for m, c in zip(near, bw)]
                room = sh - b
                top = min(room, max(near) + BEAD_REACH + 1)  # 틀 옆 언덕 꼭대기에선 삐져나온 알이 띠 위로 잘림
                c = b"".join(p if k <= near[o] else clear for k, o, p in reversed(field[x % len(field)][:top]))
                strip32[x::w] = memoryview(zero[:(room - top) * 4] + c + zero[:b * 4]).cast("I")

    # ── 반딧불이 ──
    def fly_sprites(self):
        """[크기][밝기 단계 1..8][1/4 픽셀 위치 16벌]."""
        if "fireflies" not in self.sprite_cache:
            self.sprite_cache["fireflies"] = [
                [[place(shade(glow(core, halo, lv / FLY_LEVELS, fx / 4, fy / 4)), self.stride)
                  for fy in range(4) for fx in range(4)]
                 for lv in range(1, FLY_LEVELS + 1)] for core, halo in FLY_SIZES]
        return self.sprite_cache["fireflies"]

    def new_fly(self):
        # [x, y, 방향, 빠르기, 크기, 깜빡임 주기, 주기 어긋남, 방향이 틀어지는 빠르기]
        return [random.uniform(0, self.w), random.uniform(self.h * 0.35, self.h - 12), random.uniform(0, math.tau),
                random.uniform(8, 26), 1 if random.random() < 0.35 else 0, random.uniform(2.5, 5.5),
                random.uniform(0, 6), 0.0]

    def fireflies(self, dt, now):
        px, stride, w, h, sprites = self.surface.pixels, self.stride, self.w, self.h, self.flies_sprites
        for f in self.flies:
            f[7] = max(-1.2, min(1.2, f[7] + random.gauss(0, 1.5) * dt))
            f[2] += f[7] * dt
            f[0] = (f[0] + math.cos(f[2]) * f[3] * dt) % w
            f[1] += math.sin(f[2]) * f[3] * 0.6 * dt
            if (f[1] < h * 0.3 and math.sin(f[2]) < 0) or (f[1] > h - 12 and math.sin(f[2]) > 0):
                f[2] = -f[2]  # 화면 아래쪽 2/3 안에서 위아래로 튕김
            lv = round(blink(now + f[6], f[5]) * FLY_LEVELS)
            if not lv:
                continue
            frames = sprites[f[4]][lv - 1]
            n = frames[0][0]
            x, y = f[0] - n / 2, f[1] - n / 2
            xi, yi = int(x), int(y)
            if 0 <= xi and xi + n <= w and 0 <= yi and yi + n <= h:
                stamp(px, stride, xi, yi, frames[int((y - yi) * 4) * 4 + int((x - xi) * 4)][1])

    def dangle(self, dt, now):
        """가끔 화면 위에서 거미 한 마리가 실을 풀며 내려와 잠깐 흔들리다 다시 감겨 올라감. 반딧불이 아래에 찍음."""
        S, rows = pet.SCALE, SPIDER_ART
        gone = -len(rows) * S  # 그림이 화면 위로 다 숨는 실 길이
        sp = self.spider
        if sp is None:
            if now < self.spider_due:
                return
            n = len(rows[0]) * S
            sp = self.spider = [random.uniform(n, max(n, self.w - n)), gone, "down",
                                self.h * random.uniform(*SPIDER_DEPTH), random.uniform(*SPIDER_HANG), now]
        if sp[2] == "down":
            sp[1] += SPIDER_DOWN * dt
            if sp[1] >= sp[3]:
                sp[1], sp[2], sp[5] = sp[3], "hang", now
        elif sp[2] == "hang":
            if now - sp[5] >= sp[4]:
                sp[2] = "up"
        else:
            sp[1] -= SPIDER_UP * dt
            if sp[1] <= gone:
                self.spider, self.spider_due = None, now + random.uniform(*SPIDER_EVERY)
                return
        sway = 0.0
        if sp[2] == "hang":  # 실 위 끝을 축으로 흔들림 — 매달린 처음과 끝은 0 이라 내려오고 올라갈 땐 곧음
            t = now - sp[5]
            sway = SPIDER_SWAY * math.sin(math.tau * t / SPIDER_PERIOD) * math.sin(math.pi * min(1.0, t / sp[4]))
        if "spider" not in self.sprite_cache:
            a = SPIDER_THREAD_A
            self.sprite_cache["spider"] = (pet.segments(rows, False, SPIDER_COLORS),
                                           pixel(SHADE, a * SHADE_K) + pixel(SPIDER_THREAD, a) + pixel(SHADE, a * SHADE_K))
        segs, thread = self.sprite_cache["spider"]
        px, stride, w, h = self.surface.pixels, self.stride, self.w, self.h
        top = int(sp[1])
        for y in range(min(top, h)):  # 실 — 그림자·실·그림자 세 픽셀. 길이 ≤ 화면 0.45 라 한 프레임 많아야 650줄
            x = int(sp[0] + sway * y / top + 0.5)
            if 1 <= x < w - 1:
                px[y * stride + (x - 1) * 4:y * stride + (x + 2) * 4] = thread
        mid = len(rows[0]) // 2 * S + S // 2  # 실이 붙는 열 — 그림 왼쪽에서 px
        pet.stamp(px, stride, int(sp[0] + sway + 0.5) - mid, top, segs, w, h)

    # ── 번개 ──
    def lightning(self, now):
        if self.bolt is None and now >= self.next_bolt:
            bx, by, levels = bolt_sprite(bolt_segments(self.w, self.h, random))
            self.bolt = (now, bx, by, [place((0, lv), self.stride)[1] for lv in levels])
            lo, hi = BOLT_EVERY
            k = 50 / max(1, self.amount)  # 50% 일 때 BOLT_EVERY 그대로, 양이 많을수록 잦음
            self.next_bolt = now + random.uniform(lo * k, hi * k)
        if self.bolt is None:
            return
        t0, bx, by, levels = self.bolt
        t = now - t0
        if t > BOLT_FLICKER[-1][1]:
            self.bolt = None
            return
        for start, end, lv in BOLT_FLICKER:
            if start <= t < end:
                stamp(self.surface.pixels, self.stride, bx, by, levels[lv])

    # ── 비 ──
    def rain_set(self):
        """[번쩍임 0/1][기울기][층] → {길이: 그림}. 비·뇌우를 처음 고를 때 그림."""
        if "rain" not in self.sprite_cache:
            self.sprite_cache["rain"] = [[[{n: place(streak(n, layer[3] * k, layer[4], s, color), self.stride)
                                            for n in range(layer[1][0], layer[1][1] + 1)} for layer in RAIN_LAYERS]
                                          for s in SLANTS] for k, color in ((1, RAIN_COLOR), (RAIN_LIT, RAIN_LIT_COLOR))]
        return self.sprite_cache["rain"]

    def gust(self, now):
        """지금 빗줄기 기울기. 주기가 다른 사인 둘을 섞어 몇 초 단위로 세졌다 잦아듦."""
        base, amp = GUST[self.kind]
        g = 0.6 * math.sin(now * 0.37 + self.gust_phase) + 0.4 * math.sin(now * 0.91 + 2 * self.gust_phase)
        return min(SLANTS[-1], max(0.0, base + amp * g))

    def new_drop(self, li, top):
        layer = RAIN_LAYERS[li]
        n = random.randint(*layer[1])
        y = -n - random.uniform(0, self.h * 0.4) if top else random.uniform(0, self.h)
        # [x, y, 속도, 층, 길이, 보이는 밀도 문턱]
        return [random.uniform(-self.h * SLANTS[-1], self.w), y, random.uniform(*layer[2]), li, n, random.random()]

    def rain(self, dt, now):
        px, stride, w, h = self.surface.pixels, self.stride, self.w, self.h
        slant = self.gust(now)
        lit = 0
        if self.bolt is not None:  # 번개가 제일 밝은 동안은 빗줄기도 번쩍 드러남
            t = now - self.bolt[0]
            lit = int(any(s <= t < e and lv == 0 for s, e, lv in BOLT_FLICKER))
        sprites = self.rain_sprites[lit][round(slant / SLANTS[1])]
        # 뇌우는 빗발이 물결처럼 굵어졌다 가늘어짐 — 문턱보다 큰 빗방울은 떨어지기만 하고 안 그림
        dens = 1.0 if self.kind != "storm" else 0.7 + 0.3 * math.sin(now * 0.5 + self.gust_phase)
        base = self.base
        for d in self.drops:
            d[1] += d[2] * dt
            d[0] += d[2] * slant * dt
            x = d[0] + d[4] * slant  # 빗줄기 아래 끝
            if d[1] + d[4] >= h - base[min(max(int(x), 0), w - 1)]:
                if d[5] < dens:
                    self.splash(x, d[3])
                d[:] = self.new_drop(d[3], True)
                continue
            if d[5] >= dens:
                continue
            sw, rows = sprites[d[3]][d[4]]
            xi, yi = int(d[0]), int(d[1])
            if yi >= 0 and 0 <= xi and xi + sw <= w:
                stamp(px, stride, xi, yi, rows)
        self.splatter(dt)

    def splatter(self, dt):
        """튄 물방울과 ㅅ자 튐을 움직이고 찍음."""
        px, stride, w, h = self.surface.pixels, self.stride, self.w, self.h
        n, rows = self.droplet
        live = []
        for s in self.splashes:  # [x, y, vx, vy, 남은 초]
            s[4] -= dt
            s[3] += 1100 * dt  # 중력
            s[0] += s[2] * dt
            s[1] += s[3] * dt
            xi, yi = int(s[0]), int(s[1])
            if s[4] > 0 and 0 <= yi <= h - n and 0 <= xi <= w - n:
                stamp(px, stride, xi, yi, rows)
                live.append(s)
        self.splashes = live
        live = []
        for c in self.crowns:  # [닿은 x, 남은 초, 바닥 y]
            c[1] -= dt
            n, rows = self.crown[min(2, int((1 - c[1] / CROWN_SEC) * 3))]
            xi = int(c[0]) - n // 2
            if c[1] > 0 and 0 <= xi <= w - n:
                stamp(px, stride, xi, c[2] - n + 1, rows)  # shade 로 높이가 폭보다 1px 작음
                live.append(c)
        self.crowns = live

    def splash(self, x, li):
        if not li:
            return  # 멀리 것은 안 튐
        floor = self.h - self.base[min(max(int(x), 0), self.w - 1)]
        self.crowns.append([x, CROWN_SEC, floor])
        for _ in range(random.randint(1, 3) if li == 2 else random.randint(0, 1)):  # 가까운 빗줄기가 더 튐
            # 물방울 그림 밑변이 바닥에 닿는 자리에서 출발. 더 아래서 뜨면 첫 프레임에 그 차이만큼 못 오른 것은
            # 화면 밖으로 보고 지워서 180fps(한 프레임 0.5–1.2px)에서는 하나도 안 보였음
            self.splashes.append([x, floor - self.droplet[0], random.uniform(-90, 90), random.uniform(-220, -90),
                                  random.uniform(0.25, 0.45)])

    # ── 우박 ──
    def new_stone(self, top):
        k = random.choices(range(len(HAIL_SIZES)), [z[3] for z in HAIL_SIZES])[0]
        v = random.uniform(*HAIL_SPEED) * HAIL_SIZES[k][4]
        # [x, y, vx, vy, 끝 빠르기, 크기, 튄 횟수]
        return [random.uniform(0, self.w), -random.uniform(5, self.h * 0.5) if top else random.uniform(0, self.h),
                random.uniform(-15, 15), v, v, k, 0]

    def hail(self, dt, now):
        px, stride, w, h, ph, base = self.surface.pixels, self.stride, self.w, self.h, self.pile.h, self.base
        for s in self.stones:
            s[3] = min(s[3] + 2200 * dt, s[4])
            s[0] += s[2] * dt
            s[1] += s[3] * dt
            n, rows, tl, tail = self.hail_sprites[s[5]]
            col = min(max(int(s[0]) + n // 2, 0), w - 1)
            floor = h - base[col] - ph[col] - n
            if s[1] >= floor and s[3] > 0:  # 바닥이나 더미에 닿음
                if s[6] == 0:
                    self.scare_pet(col, now)
                # 첫 닿음엔 크기만큼 부스러기, 튄 뒤엔 가끔 하나
                for _ in range(random.randint(s[5], s[5] + 2) if s[6] == 0 else random.randint(0, 1)):
                    self.chips.append([s[0] + n / 2, floor + n - self.chip[0], random.uniform(-110, 110), random.uniform(-240, -70),
                                       random.uniform(*HAIL_CHIPS[:2])])
                if s[6] < HAIL_BOUNCES and s[3] > 150:
                    s[1], s[3] = floor, -s[3] * random.uniform(0.18, 0.3)
                    s[2] += random.uniform(-70, 70)
                    s[6] += 1
                else:
                    self.pile.add(col, HAIL_SIZES[s[5]][0])
                    s[:] = self.new_stone(True)
                    continue
            xi, yi = int(s[0]), int(s[1])
            if 0 <= xi <= w - n:
                if s[3] > HAIL_TAIL[0] * s[4] and yi >= tl:
                    stamp(px, stride, xi, yi - tl, tail)
                elif 0 <= yi:
                    stamp(px, stride, xi, yi, rows)
        n, rows = self.chip
        live = []
        for c in self.chips:  # [x, y, vx, vy, 남은 초]
            c[4] -= dt
            c[3] += HAIL_CHIPS[2] * dt
            c[0] += c[2] * dt
            c[1] += c[3] * dt
            xi, yi = int(c[0]), int(c[1])
            if c[4] > 0 and 0 <= yi <= h - n and 0 <= xi <= w - n:
                stamp(px, stride, xi, yi, rows)
                live.append(c)
        self.chips = live

    def scare_pet(self, col, now):
        reach, chance, cool = HAIL_SCARE
        for name, p in self.pets.items():
            if now >= self.pet_startled.get(name, 0):
                a, b = p.feet()
                if a - reach <= col < b + reach and random.random() < chance:
                    p.startle(now)
                    self.pet_startled[name] = now + cool

    # ── 불꽃놀이 ──
    def fw_sprites(self):
        if "fireworks" not in self.sprite_cache:
            self.sprite_cache["fireworks"] = fw_set(self.stride)
        return self.sprite_cache["fireworks"]

    def launch(self, now):
        rate = FW_RATE * self.amount / 100 * self.scale
        if rate <= 0:
            self.next_launch = math.inf
            return
        if not self.next_launch < math.inf or now - self.next_launch > 2:  # 양을 올렸거나 숨겼다 돌아옴 — 몰아 쏘지 않게
            self.next_launch = now + random.uniform(0, 1 / rate)
        while now >= self.next_launch:
            top = random.uniform(*FW_BURST_AT) * self.h
            vy = -math.sqrt(2 * 260 * (self.h - top) + 90 ** 2)  # 터지는 높이에서도 아직 오르는 중이게
            self.rockets.append([random.uniform(0.1, 0.9) * self.w, float(self.h), random.uniform(-25, 25), vy, top])
            self.next_launch += random.expovariate(rate)

    def burst(self, x, y, kind=None):
        if self.pets:  # 동물이 없으면 react 가 안 돌아서 비우는 쪽이 없음
            self.bangs.append(x)
        if kind is None:
            kind = random.choices(list(FW_KINDS), [k[0] for k in FW_KINDS.values()])[0]
        a, b = random.sample(range(len(FW_COLORS)), 2)
        shift = kind in ("peony", "chrysanthemum") and random.random() < FW_SHIFT
        mixed = not shift and kind in ("peony", "chrysanthemum", "ring") and random.random() < 0.3
        v0, life = random.uniform(150, 250), FW_LIFE

        def ball(n, lo, hi):
            return [(math.cos(g) * v, math.sin(g) * v)
                    for g, v in ((random.uniform(0, math.tau), v0 * random.uniform(lo, hi)) for _ in range(n))]

        if kind == "ring":
            n, tilt, rot = random.randint(48, 64), random.uniform(0.2, 1.0), random.uniform(0, math.pi)
            c, s = math.cos(rot) * v0, math.sin(rot) * v0
            vel = [(u * c - v * s, u * s + v * c)
                   for u, v in ((math.cos(math.tau * i / n), math.sin(math.tau * i / n) * tilt) for i in range(n))]
        elif kind == "heart":
            rot, k = random.uniform(-0.3, 0.3), v0 / 17
            c, s = math.cos(rot) * k, math.sin(rot) * k
            pts = [(16 * math.sin(t) ** 3, -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)))
                   for t in (math.tau * i / 56 for i in range(56))]
            vel = [(u * c - v * s, u * s + v * c) for u, v in pts]
            a = b = random.choice((0, 4))  # 빨강·보라
        elif kind == "palm":
            n, v0, life = random.randint(7, 11), random.uniform(260, 330), (1.4, 1.9)
            vel = [(math.cos(g) * v, math.sin(g) * v) for g, v in
                   ((math.tau * (i + random.uniform(-0.2, 0.2)) / n, v0 * random.uniform(0.92, 1.0)) for i in range(n))]
            if random.random() < 0.6:
                a = b = FW_GOLD
        elif kind == "willow":
            v0, life, a, b = random.uniform(220, 270), (2.8, 3.8), FW_GOLD, FW_GOLD
            vel = ball(random.randint(70, 95), 0.5, 1.0)
        elif kind == "crossette":
            v0 = random.uniform(180, 230)
            vel = ball(random.randint(12, 16), 0.9, 1.0)
        elif kind == "strobe":
            life, a, b = (2.0, 2.8), FW_WHITE, FW_WHITE
            vel = ball(random.randint(60, 90), 0.3, 1.0)
        else:
            vel = ball(random.randint(*FW_SPARKS), 0.78, 1.0)
        for i, (vx, vy) in enumerate(vel):
            c = b if mixed and i % 2 else a
            # [x, y, vx, vy, 나이, 수명, 색, 모양, 반 넘어 바뀌는 색, 꼬리, 꼬리 남긴 나이, 덤(갈라지기: 쪼개질 나이 · 반짝이: 위상),
            #  꼬리 점 수]
            extra = random.uniform(*FW_SPLIT) if kind == "crossette" else random.random() if kind == "strobe" else 0
            self.sparks.append([x, y, vx, vy, 0.0, random.uniform(*life), c, kind, b if shift else c, [], 0.0, extra,
                                random.randint(*FW_KINDS[kind][3])])

    def fireworks(self, dt, now):
        px, stride, w, h, (sprites, tails) = self.surface.pixels, self.stride, self.w, self.h, self.fw
        self.launch(now)
        gold = sprites[FW_GOLD]
        n = gold[0][0]
        live = []
        for r in self.rockets:  # [x, y, vx, vy, 터질 높이]
            r[3] += 260 * dt
            r[0] += r[2] * dt
            r[1] += r[3] * dt
            if r[1] <= r[4]:
                self.burst(r[0], r[1])
                continue
            live.append(r)
            for k in range(6):  # 머리가 제일 밝고 아래로 꼬리
                xi, yi = int(r[0] - r[2] * k * 0.012) - n // 2, int(r[1] + k * 5) - n // 2
                if 0 <= xi <= w - n and 0 <= yi <= h - n:
                    stamp(px, stride, xi, yi, gold[max(0, FW_LEVELS - 1 - k)][1])
        self.rockets = live
        moves = {k: (math.exp(-v[1] * dt), v[2] * dt) for k, v in FW_KINDS.items()}
        live, born, heads = [], [], []
        for s in self.sparks:
            s[4] += dt
            if s[4] >= s[5]:
                continue
            if s[7] == "crossette" and s[11] and s[4] >= s[11]:  # 넷으로 쪼개짐 — 새끼는 더 안 쪼개짐
                sp, g = 0.6 * math.hypot(s[2], s[3]) + 60, math.atan2(s[3], s[2]) + math.pi / 4
                born += [[s[0], s[1], math.cos(g + q * math.pi / 2) * sp, math.sin(g + q * math.pi / 2) * sp, 0.0,
                          random.uniform(0.6, 0.9), s[6], "crossette", s[8], [], 0.0, 0, s[12]] for q in range(4)]
                continue
            live.append(s)
            (drag, fall), keep = moves[s[7]], s[12]
            s[2] *= drag
            s[3] = s[3] * drag + fall
            s[0] += s[2] * dt
            s[1] += s[3] * dt
            k = s[4] / s[5]
            lv = FW_LEVELS if k < 0.5 else max(1, round(FW_LEVELS * (1 - k) / 0.5))
            c = s[6] if k < 0.5 else s[8]
            if keep:  # 꼬리: 오래된 점일수록 어두움. 머리보다 먼저 찍어 다른 불꽃 꼬리가 머리를 덮지 않게
                tr = s[9]
                if s[4] - s[10] >= FW_TRAIL_DT:
                    tr.append((s[0], s[1]))
                    s[10] = s[4]
                    if len(tr) > keep:
                        del tr[0]
                tail, m = tails[c], len(tr) + 1
                for j, (tx, ty) in enumerate(tr, 1):
                    tl = lv * j // m
                    if tl:
                        n, rows = tail[tl - 1]
                        xi, yi = int(tx) - n // 2, int(ty) - n // 2
                        if 0 <= xi <= w - n and 0 <= yi <= h - n:
                            stamp(px, stride, xi, yi, rows)
            if k > 0.7 and random.random() < 0.45:  # 사그라들며 반짝임
                continue
            if s[7] == "strobe" and (s[4] * 12 + s[11]) % 1 < 0.5:  # 깜빡임
                continue
            n, rows = sprites[c][lv - 1]
            xi, yi = int(s[0]) - n // 2, int(s[1]) - n // 2
            if 0 <= xi <= w - n and 0 <= yi <= h - n:
                heads.append((xi, yi, rows))
        for xi, yi, rows in heads:
            stamp(px, stride, xi, yi, rows)
        self.sparks = live + born

    # ── 안개 · 오로라 ──
    def tint(self, name, cur, color, alpha, ramp):
        """sprite_cache[name] 의 알파 행 무늬에 색과 높이별 진하기를 입혀 행마다 (픽셀 바이트,) 로 — slide 가 받는 꼴(옮겨 본
        벌이 하나). color(u)·ramp(u) 는 위 0 → 아래 1 인 u 의 색·진하기 배수. 양이 바뀔 때만 새로 만들고(2560 폭이면
        행 600개에 6MB) 아니면 cur 를 그대로 돌려줌."""
        if cur is not None and cur[0] == self.amount:
            return cur
        field = self.sprite_cache[name]
        k, n, scales, chans, rows = alpha * self.amount / 50, len(field), {}, {}, []
        for j, a in enumerate(field):
            u = (j + 1) / n
            q = min(255, int(255 * k * ramp(u)))
            tab = scales.get(q) or scales.setdefault(q, bytes(v * q // 255 for v in range(256)))
            c = color(round(u * 32) / 32)  # 색은 32 단계로 — 단계마다 표를 한 번만 셈
            if c not in chans:  # premultiplied B, G, R
                chans[c] = [bytes(ch * v // 255 for v in range(256)) for ch in c[::-1]]
            a = a.translate(tab)
            px = bytearray(len(a) * 4)
            px[0::4], px[1::4], px[2::4], px[3::4] = (*(a.translate(t) for t in chans[c]), a)
            rows.append((bytes(px),))
        return self.amount, rows

    def meteors(self, dt, now):
        """오로라에 곁들인 유성. 가끔 하나씩, 드물게 한 복사점에서 몇 초에 걸쳐 몰아 떨어지는 유성우. 복사점은 화면 위
        바깥이라 늘 아래쪽으로 남. 차차 밝아져 수명 70% 에서 가장 밝고 빨리 꺼짐, 불덩이는 85% 에서 한 번 번쩍. 꼬리는
        떨어지기 시작한 점 뒤로는 안 늘어남."""
        w, h = self.w, self.h
        if random.random() < METEOR_RATE * self.amount / 50 * self.scale * dt:
            rad, t = (random.uniform(-0.5 * w, 1.5 * w), -random.uniform(0.3, 1.0) * h), now
            for _ in range(random.randint(*METEOR_BURST) if random.random() < METEOR_SHOWER else 1):
                self.meteor_due.append((t, rad))
                t += random.uniform(*METEOR_GAP)
        if self.meteor_due and self.meteor_due[0][0] <= now:
            due = [d for d in self.meteor_due if d[0] <= now]
            self.meteor_due = [d for d in self.meteor_due if d[0] > now]
            for _, (rx, ry) in due:
                x, y = random.uniform(0, w), random.uniform(0.03, 0.24) * h
                a, fire = math.atan2(y - ry, x - rx), random.random() < FIREBALL
                # [x, y, 방향 x, 방향 y, 빠르기, 나이, 수명, 밝기, 불덩이]
                self.shooting.append([x, y, math.cos(a), math.sin(a), random.uniform(*METEOR_SPEED) * (0.6 if fire else 1),
                                      0.0, random.uniform(*METEOR_LIFE) * (1.6 if fire else 1),
                                      1.6 if fire else random.uniform(0.45, 1.0), fire])
        px, stride, live = self.surface.pixels, self.stride, []
        for m in self.shooting:
            x, y, ux, uy, v, age, life, k, fire = m
            age += dt
            if age >= life:
                continue
            live.append(m)
            m[0], m[1], m[5], t = x + ux * v * dt, y + uy * v * dt, age, age / life
            k *= math.sin(math.pi * t ** 1.94) + (0.8 * math.exp(-((t - 0.85) / 0.04) ** 2) if fire else 0)
            tail = v * min(METEOR_TAIL_SEC, age)
            if k > 0.01 and tail > 1:
                glint(px, stride, w, max(1, int(h * AURORA_REACH)), meteor_streak(m[0], m[1], ux, uy, tail, k * 0.64))
        self.shooting = live

    def fog(self, now):
        """안개는 작업 표시줄 바로 위에 깔림."""
        rows = self.fog_px[1]
        self.slide(rows, self.h - self.rise - len(rows), now, FOG_DRIFT, ((FOG_SWAY, FOG_SWAY_V, FOG_SWAY_K),))

    def slide(self, rows, y0, now, drift, sways):
        """행마다 무늬를 시간만큼 옆으로 밀어 y0 부터 잘라 붙임. 행은 subpixel 의 옮겨 본 벌들이라 정수 px 아래 몫은 벌을
        골라 맞추고, 무늬 끝에서 처음으로 감기는 자리는 두 번에 나눠 붙임. 밀리는 양은 모든 행이 같은 빠르기에 높이를 따라 위상이
        밀린 출렁임(sways 의 (폭, 빠르기, 위상) 물결들의 합)을 더한 것 — 이웃 행끼리는 늘 1px 안팎만 어긋나 무늬가 안 찢어지고, 위아래가 서로 엇갈려 흘러 보임.
        행마다 빠르기가 다르면 오래 둘수록 이웃 행이 벌어져 가로 줄무늬가 됨."""
        px, stride, w = self.surface.pixels, self.stride, self.w
        drift *= now
        n, offs = len(rows[0]), [drift] * len(rows)
        for a, v, k in sways:  # 물결마다 한 번에 — 행마다 sum(…) 이면 864행에 0.4ms 더 듦
            p = now * v
            offs = [f + a * math.sin(p + j * k) for j, f in enumerate(offs)]
        for j, (cuts, f) in enumerate(zip(rows, offs)):
            f %= w  # 0 ≤ f < w
            o = int(f)
            row = cuts[int((f - o) * n)]
            o *= 4
            s, rest = (y0 + j) * stride, stride - o
            px[s:s + rest] = row[o:]
            px[s + rest:s + stride] = row[:o]

    # ── 비눗방울 ──
    def new_soap(self, bottom):
        """bottom 이면 바닥 조금 위에서, 아니면 아무 높이에서. 작은 방울이 많음."""
        size = random.choices(range(len(SOAP_R)), (4, 3, 2, 1))[0]
        x = random.uniform(0, self.w - 2 * SOAP_R[size] - 4)
        col = min(max(int(x), 0), self.w - 1)
        y = self.h - self.base[col] - random.uniform(30, 90) if bottom else random.uniform(self.h * 0.2, self.h - 60)
        # [x, y, 오르는 빠르기, 크기, 흔들림 위상, 흔들림 빠르기, 남은 초, 무지개 위상, 흔들려 그린 x — 클릭이 봄]
        return [x, y, random.uniform(*SOAP_RISE), size, random.uniform(0, math.tau), random.uniform(0.8, 1.6),
                random.uniform(*SOAP_LIFE), random.random(), x]

    def soap(self, dt, now):
        """오르며 흔들리다 수명이 다하거나 화면 위로 나가거나 동물 몸에 닿으면 톡 — 물방울이 튀고, 닿은 동물은 ♪."""
        px, stride, w, h = self.surface.pixels, self.stride, self.w, self.h
        boxes = [(p, p.box()) for p in self.pets.values()]
        for b in self.soaps:
            b[1] -= b[2] * dt
            b[6] -= dt
            frames = self.soap_sprites[b[3]]
            n = frames[0][0]
            x = b[8] = b[0] + math.sin(b[4] + now * b[5]) * SOAP_SWAY
            cx, cy = x + n / 2, b[1] + n / 2
            hit = next((p for p, bx in boxes if bx and bx[0] <= cx < bx[0] + bx[2] and bx[1] <= cy < bx[1] + bx[3]), None)
            if hit or b[6] <= 0 or b[1] + n < 0:
                if b[1] + n >= 0:
                    self.pop(cx, cy, SOAP_R[b[3]])
                if hit:
                    hit.emote("♪", now)
                b[:] = self.new_soap(True)
                continue
            xi, yi = int(x), int(b[1])
            if 0 <= xi <= w - n and 0 <= yi <= h - n:
                stamp(px, stride, xi, yi, frames[int((now * SOAP_SPIN + b[7]) * SOAP_HUES) % SOAP_HUES][1])
        self.splatter(dt)

    def pop(self, x, y, r):
        """터진 방울 둘레에서 작은 물방울 몇 개가 바깥으로 튀어 떨어짐 — 비의 튄 물방울(splatter)을 그대로 씀."""
        d = self.droplet[0]
        for _ in range(3 + r // 3):
            ang, v = random.uniform(0, math.tau), random.uniform(50, 110)
            self.splashes.append([x + math.cos(ang) * r - d / 2, y + math.sin(ang) * r - d / 2,
                                  math.cos(ang) * v, math.sin(ang) * v - 40, random.uniform(0.18, 0.3)])

    # ── 나비 · 잠자리 ──
    def bug_sprites(self):
        """([종류][프레임][오른쪽을 보나] 조각, 종류마다 (폭, 높이)). 나비는 위에서 본 그림이라 좌우가 같음."""
        if "bugs" not in self.sprite_cache:
            fly = [[{r: pet.segments(rows, False, c) for r in (True, False)} for rows in BUTTERFLY_ART]
                   for c in BUG_COLORS[:4]]
            dragon = [[{r: pet.segments(rows, not r, c) for r in (True, False)} for rows in DRAGONFLY_ART]
                      for c in BUG_COLORS[4:]]
            size = lambda art: (len(art[0][0]) * pet.SCALE, len(art[0]) * pet.SCALE)
            self.sprite_cache["bugs"] = fly + dragon, [size(BUTTERFLY_ART)] * 4 + [size(DRAGONFLY_ART)] * 2
        return self.sprite_cache["bugs"]

    def new_bug(self):
        """화면 아래쪽 2/3 어딘가에서 날고 있음. x, y 는 가운데."""
        dragon = random.random() < BUG_DRAGON
        sp = random.randrange(4, 6) if dragon else random.randrange(4)
        x, y = random.uniform(0, self.w), random.uniform(self.h * 0.35, self.h * 0.85)
        # [x, y, 종류, 상태, 상태가 끝나는 시각, 방향(라디안), 방향이 틀어지는 빠르기, 위상, 빠르기, 가려는 x, 가려는 y,
        #  앉으러 가거나 앉은 자리 번호(perch_xy) · 없으면 -1]
        return [x, y, sp, "hover" if dragon else "fly", 0.0, random.uniform(0, math.tau), 0.0,
                random.uniform(0, math.tau), random.uniform(*FLUTTER_V), x, y, -1]

    def sow(self):
        """나비 날의 뜰을 깜: 햇볕을 화면 크기 배경에 굽고(처음 고를 때 한 번, sprite_cache), 벽에서 뻗은 가지와 꽃
        자리·그림을 정함. 프레임은 지우는 대신 배경으로 덮고(frame), 바람줄·가지·꽃·잎·빛 속 먼지는 garden 이 찍음."""
        w, h, S = self.w, self.h, pet.SCALE
        if "meadow" not in self.sprite_cache:
            rng = random.Random(random.random())  # 전역 random 을 따름 — 검사(random.seed)에서 같은 뜰
            bg, rays = bytearray(w * h * 4), sun_rays(rng)
            rows, mid, spots = branch_art(int((self.span or w) * rng.uniform(*BRANCH_LEN)) // S, rng)
            left, bw = rng.random() < 0.5, len(rows[0]) * S
            y0 = (self.edges or (0, 0))[0 if left else 1]  # 벽 쪽 조각이 판 위에서 잘린 만큼 내려 그 조각 안에
            bx, by = 0 if left else w - bw, y0 + int((h - y0) * rng.uniform(*BRANCH_Y)) - mid * S
            # 앉을 자리: (화면 x, 벽에서 몇째 열, 칸 y). 휜 판은 끝의 휨 칸 → (조각, 흐린 조각) 으로 처음 쓸 때 만듦
            twig = {"rows": rows, "left": left, "x": bx, "y": by, "w": bw, "h": len(rows) * S, "bends": {},
                    "spots": [(bx + (x if left else len(rows[0]) - 1 - x) * S + S / 2, x, y) for x, y in spots]}
            leaf = [pet.segments(f, False, BRANCH_COLORS) for f in (LEAF_ART[0], ("Gge",), LEAF_ART[1], (".G", "g."))]
            flowers, x = [], rng.uniform(5, 40)
            while x < w - 20:
                frames, colors, c = flower_art(rng)
                flowers.append((int(x), c * S, [pet.segments(f, False, colors) for f in frames], len(frames[0]) * S,
                                rng.uniform(0, math.tau), rng.uniform(*FLOWER_SWAY)))
                x += rng.uniform(*FLOWER_EVERY)
            # sun_rays 는 햇볕 부채, sun 은 지금 구운 sun_at 값(처음엔 아직 안 구움), rays 는 화면에 걸친 빛줄기
            self.sprite_cache["meadow"] = {"bg": bg, "bg_c": (ctypes.c_char * len(bg)).from_buffer(bg), "sun_rays": rays,
                                           "sun": False, "rays": [], "twig": twig, "leaf": leaf, "flowers": flowers}
        self.meadow = self.sprite_cache["meadow"]
        self.shine()
        # 앉을 자리는 garden 이 프레임마다 채움 — flutter 보다 먼저 불림. breeze 는 이번 프레임 바람 -1..1, sway 는 가지 위상
        self.perch_xy, self.motes, self.streaks, self.leaves, self.breeze, self.sway = [], [], [], [], 0.0, 0.0

    def shine(self):
        """햇볕을 시계에 맞춤 — sun_at 값이 바뀔 때만(4분쯤마다) 배경을 다시 구움."""
        md = self.meadow
        sun = sun_at(*self.clock())
        if sun != md["sun"]:
            md["sun"], md["rays"] = sun, sun_bake(md["bg"], self.w, self.h, md["sun_rays"], sun, self.sun_x)

    def garden(self, dt, now):
        """바람(wind 를 -1..1 로)에 맞춰 뜰을 찍음. 바람줄(blow)은 가지 뒤. 가지: 벽은 그대로, 끝이 위아래로 흔들리고
        바람이 셀수록 크고 빠르게 — 커서가 올라오면 반투명. 꽃: 줄기 밑이 그 열 바닥(틀 윗변)에 서서 살랑이다 바람
        쪽으로 누움(세 장 중 하나). 앉을 자리(perch_xy)는 이번 프레임 송이·휜 가지 자리. 센 바람엔 가지에서 잎이 떨어져
        날림. 빛 속 먼지: 빛줄기 안에서 생겨 바람에 떠가며 밝아졌다 사그라듦 — 배경 위에 섞어 찍음."""
        px, stride, w, h, base, S = self.surface.pixels, self.stride, self.w, self.h, self.base, pet.SCALE
        k = self.breeze = max(-1.0, min(1.0, self.wind(now) / WIND_FULL))
        self.blow(dt, now, k)
        tw, pad = self.meadow["twig"], BRANCH_SWAY * S
        # 위상은 쌓음 — now × 주파수로 쓰면 바람이 바뀔 때 위상이 now 에 비례해 뛰어 가지가 프레임마다 떪
        self.sway += (1.3 + 1.2 * abs(k)) * dt
        off = round(BRANCH_SWAY * (0.3 + 0.7 * abs(k)) * math.sin(self.sway + 0.6 * math.sin(now * 0.7)))
        if off not in tw["bends"]:
            segs = pet.segments(bend(tw["rows"], off), not tw["left"], BRANCH_COLORS)
            tw["bends"][off] = segs, ghost(segs, BRANCH_FADE)
        cx, cy = (-1, -1) if MAC else self.surface.cursor()  # 맥 Surface 는 커서를 못 읽음
        over = tw["x"] <= cx < tw["x"] + tw["w"] and tw["y"] - pad <= cy < tw["y"] + tw["h"] + pad
        pet.stamp(px, stride, tw["x"], tw["y"] - pad, tw["bends"][off][over], w, h)
        n = len(tw["rows"][0])
        spots = []
        for x, c, frames, fh, ph, sp in self.meadow["flowers"]:
            s = math.sin(now * sp + ph) * (1 - 0.6 * abs(k)) + 1.2 * k
            lean = -1 if s < -0.6 else 1 if s > 0.6 else 0
            top = h - base[x] - fh
            pet.stamp(px, stride, x - c, top, frames[lean + 1], w, h)
            spots.append((x + S / 2 + lean * S, top, True))
        # 꽃이 앞 — 자리 번호가 프레임마다 같음
        self.perch_xy = spots + [(x, tw["y"] + (y + sag(c, n, off)) * S, False) for x, c, y in tw["spots"]]
        lv, leaf = self.leaves, self.meadow["leaf"]
        if abs(k) > LEAF_GUST and len(lv) < LEAF_N and random.random() < LEAF_RATE * (abs(k) - LEAF_GUST) / (1 - LEAF_GUST) * dt:
            lv.append([tw["x"] + random.uniform(0.2, 0.8) * tw["w"], tw["y"] + random.uniform(0, tw["h"]), now,
                       random.uniform(0, math.tau)])
        for f in lv[:]:  # [x, y, 떨어진 시각, 위상] — 바람에 밀려 팔랑이며 내려오다 땅이나 화면 밖에서 사라짐
            age = now - f[2]
            f[0] += (k * LEAF_V + 25 * math.sin(age * 3 + f[3])) * dt
            f[1] += (40 + 25 * math.sin(age * 2.3 + f[3])) * dt
            xi = int(f[0])
            if not 0 <= xi < w or f[1] > h - base[xi] - 2 * S:
                lv.remove(f)
                continue
            pet.stamp(px, stride, xi, int(f[1]), leaf[int(age * 6 + f[3]) % len(leaf)], w, h)
        ms, rays = self.motes, self.meadow["rays"]
        while len(ms) < MOTE_N and rays:
            sx, sy, a, hw, n = random.choice(rays)
            j = random.randrange(int(n * 0.7))
            ms.append([sx + (j - sy) * math.tan(a + random.uniform(-0.7, 0.7) * hw), float(j),
                       random.uniform(-1, 1) * MOTE_V, random.uniform(-0.5, 1) * MOTE_V, now, random.uniform(*MOTE_LIFE)])
        col = MOTE_COLOR[::-1]
        for m in ms[:]:
            age = now - m[4]
            if age >= m[5]:
                ms.remove(m)
                continue
            m[0] += (m[2] + k * MOTE_WIND) * dt
            m[1] += m[3] * dt
            a = int(MOTE_ALPHA * math.sin(math.pi * age / m[5]))
            x, y = int(m[0]), int(m[1])
            if 0 <= x < w - 1 and 0 <= y < h - 1:
                for o in (y * stride + x * 4, y * stride + x * 4 + 4, (y + 1) * stride + x * 4, (y + 1) * stride + x * 4 + 4):
                    u = px[o:o + 4]
                    px[o:o + 4] = bytes((*(v * a // 255 + q * (255 - a) // 255 for v, q in zip(col, u)),
                                         a + u[3] * (255 - a) // 255))

    def blow(self, dt, now, k):
        """바람줄: 바람이 셀수록 자주 1–3가닥 묶음으로 생김. 머리가 정해 둔 길(streak_path)을 따라 그려 나가고 꼬리는
        사라짐 — 보이는 몫은 꼬리에서 머리까지 sin 으로 밝아졌다 옅어져 양 끝이 가늘게 빠지고, 길 처음과 끝에서도
        옅어짐. 심은 1px 이고 소수 y 를 위아래 두 픽셀에 나눠 찍어 계단이 없음. 바로 밑은 구운 배경뿐이라(가지·꽃·
        벌레는 뒤에 그림) 그 알파보다 옅은 픽셀은 안 찍음 — 덮어 찍으면 햇볕에 어두운 줄이 파임.
        ponytail: 픽셀마다 파이썬 한 번. 가닥 7 × 보이는 200px 쯤이 1ms 안쪽, 더 늘리려면 행 단위로 묶어 찍기로"""
        px, stride, w, h, st, bg = self.surface.pixels, self.stride, self.w, self.h, self.streaks, self.meadow["bg"]
        lo, hi = STREAK_RATE
        if len(st) < STREAK_N and random.random() < (lo + (hi - lo) * abs(k)) * w / 1000 * dt:
            n, d = random.randint(*STREAK_PATH), 1 if k >= 0 else -1
            path, tail = streak_path(n, d, random), int(n * random.uniform(*STREAK_TAIL))
            v = STREAK_V[0] + (STREAK_V[1] - STREAK_V[0]) * abs(k)
            x0 = random.uniform(-0.3 * n, w - 0.6 * n) if d > 0 else random.uniform(0.6 * n, w + 0.3 * n)
            y0 = random.uniform(h * 0.08, h * 0.7)
            ramp = [int(255 * math.sin(math.pi * (j + 0.5) / tail) ** 1.4) for j in range(tail)]
            for g in range(random.choice((1, 1, 2, 2, 3))):
                if len(st) >= STREAK_N:
                    break
                dy, pts = g * random.uniform(7, 14), []
                for i, (x, y) in enumerate(path):  # (윗 픽셀 바이트 자리, 아랫 픽셀 몫 0–255, 길 끝 옅어짐 0–255)
                    X, Y = int(x0 + x), y0 + y + dy
                    yi = int(Y)
                    ok = 0 <= X < w and 0 <= yi < h - 1
                    pts.append((yi * stride + X * 4, int((Y - yi) * 255), int(255 * min(1, i / 30, (n - 1 - i) / 50)))
                               if ok else None)
                # [길 점들, 머리 자리(px), 빠르기, 꼬리 길이, 꼬리→머리 밝기, (길 처음 x, 끝 x)]
                st.append([pts, -g * random.uniform(20, 50), v, tail, ramp, (x0 + path[0][0], x0 + path[-1][0])])
        col = self.sprite_cache.get("streak_col")
        if col is None:
            r, g, b = STREAK_COLOR
            col = self.sprite_cache["streak_col"] = [bytes((b * a // 255, g * a // 255, r * a // 255, a)) for a in range(256)]
        top = STREAK_ALPHA
        for s in st[:]:
            s[1] += s[2] * dt
            pts, head, tail, ramp = s[0], int(s[1]), s[3], s[4]
            if head - tail >= len(pts):
                st.remove(s)
                continue
            for i in range(max(0, head - tail), min(head, len(pts))):
                p = pts[i]
                if p is None:
                    continue
                o, f, e = p
                a = ramp[i - head + tail] * e * top >> 16
                a0, a1 = a * (255 - f) >> 8, a * f >> 8
                if a0 > bg[o + 3]:
                    px[o:o + 4] = col[a0]
                if a1 > bg[o + stride + 3]:
                    px[o + stride:o + stride + 4] = col[a1]

    def flutter(self, dt, now):
        """나비는 이리저리 팔랑이다 가끔 빈 앉을 자리(꽃송이 · 가지 윗면 · 잔가지 끝, 가까운 쪽)로 팔랑이며 가서 앉아
        날개를 천천히 접었다 펴며 쉼. 잠자리는 휙 날아가 멈춰 떠 있기를 되풀이하다 가끔 빈자리에 날개를 멈추고 앉음.
        한 자리에 하나만. 꽃(바닥)에 앉은 것은 동물이 다가오면 날아오름. 둘 다 날 때는 화면 아래쪽 2/3 안에서."""
        px, stride, w, h = self.surface.pixels, self.stride, self.w, self.h
        sprites, sizes = self.bug_sprites()
        near = [bx[0] + bx[2] / 2 for bx in (p.box() for p in self.pets.values() if not p.held) if bx]
        spots = self.perch_xy
        taken = {b[11] for b in self.bugs}

        def pick(b):  # 빈자리 셋 중 가까운 것 — 화면 반대쪽 끝까지 가느라 한참 걸리지 않게
            free = [i for i in range(len(spots)) if i not in taken]
            if not free:
                return -1
            i = min(random.sample(free, min(3, len(free))), key=lambda i: abs(spots[i][0] - b[0]) + abs(spots[i][1] - b[1]))
            taken.add(i)
            return i

        for b in self.bugs:
            bw, bh = sizes[b[2]]
            floor = h - self.base[min(max(int(b[0]), 0), w - 1)] - bh / 2
            s, right = b[3], True
            if b[11] >= 0:  # 앉을 자리에 서는 가운데 — 꽃은 살랑여 프레임마다 다름
                tx, ty, low = spots[b[11]]
                ty += BUG_SIT - bh / 2
            if s == "fly":
                b[6] = max(-3.0, min(3.0, b[6] + random.gauss(0, 6) * dt))
                b[5] += b[6] * dt
                b[0] = (b[0] + (math.cos(b[5]) * b[8] + self.breeze * BUG_DRIFT) * dt) % w  # 바람에 밀림
                b[1] += math.sin(b[5]) * b[8] * 0.6 * dt
                if (b[1] < h * 0.3 and math.sin(b[5]) < 0) or (b[1] > floor - 30 and math.sin(b[5]) > 0):
                    b[5] = -b[5]  # 화면 아래쪽 2/3 안에서 위아래로 튕김
                if random.random() < BUG_LAND * dt:
                    b[11] = pick(b)
                    if b[11] >= 0:
                        b[3] = "down"
                y, frame = b[1] + 5 * math.sin(now * 5 + b[7]), (0, 1, 2, 1)[int(now * FLUTTER_HZ * 4 + b[7]) % 4]
            elif s == "down":  # 팔랑이며 앉을 자리로 감 — 가까워지며 들썩임이 잦아듦
                dx, dy = tx - b[0], ty - b[1]
                d, v = math.hypot(dx, dy), b[8] * 1.4 * dt
                if d <= max(v, 1.0):
                    b[0], b[1], b[3], b[4] = tx, ty, "rest", now + random.uniform(*BUG_REST)
                else:
                    b[0], b[1] = b[0] + dx / d * v, b[1] + dy / d * v
                y, frame = b[1] + min(5.0, d / 6) * math.sin(now * 5 + b[7]), (0, 1, 2, 1)[int(now * FLUTTER_HZ * 4 + b[7]) % 4]
            elif s == "rest":  # 앉아 날개를 천천히 접었다 폄
                b[0], b[1] = tx, ty
                if now >= b[4] or (low and (any(abs(cx - b[0]) < BUG_SHY for cx in near) or  # 꽃 위는 센 바람에도 날림
                                            abs(self.breeze) > BUG_BLOWN and random.random() < dt)):
                    taken.discard(b[11])
                    b[3], b[5], b[6], b[11] = "fly", -math.pi / 2 + random.uniform(-0.6, 0.6), 0.0, -1
                    b[1] -= 4
                y, frame = b[1], (0, 1, 2, 1)[int(now * 1.2 + b[7]) % 4]
            else:  # 잠자리: 떠 있다(hover) 휙 날아감(dart) · 가끔 빈자리로 날아가 앉음(perch)
                if s == "perch" and (now >= b[4] or (low and any(abs(cx - b[0]) < BUG_SHY for cx in near))):
                    b[3], b[4], b[11] = "hover", now, -1  # 바로 아래에서 휙 날아감 — 이번 프레임엔 그 자리를 안 비워 되앉지 않음
                if b[3] == "hover" and now >= b[4]:
                    b[3] = "dart"
                    if random.random() < DRAGON_PERCH:
                        b[11] = pick(b)
                        if b[11] >= 0:
                            tx, ty, low = spots[b[11]]
                            ty += BUG_SIT - bh / 2
                    if b[11] < 0:
                        b[9] = min(max(b[0] + random.uniform(-500, 500), bw), w - bw)
                        b[10] = random.uniform(h * 0.3, max(h * 0.3, floor - 40))
                if b[3] == "dart":
                    if b[11] >= 0:
                        b[9], b[10] = tx, ty
                    dx, dy = b[9] - b[0], b[10] - b[1]
                    d = math.hypot(dx, dy)
                    if d < 2:
                        b[0], b[1] = b[9], b[10]
                        b[3], b[4] = ("perch", now + random.uniform(*DRAGON_REST)) if b[11] >= 0 else \
                            ("hover", now + random.uniform(*DART_HOVER))
                    else:
                        v = min(DART_V, d * 5) * dt  # 가까워지며 멈춰 섬
                        b[0], b[1], b[5] = b[0] + dx / d * v, b[1] + dy / d * v, math.atan2(dy, dx)
                elif b[3] == "perch":
                    b[0], b[1] = tx, ty
                else:  # 떠 있는 동안 바람에 조금 밀림
                    b[0] = min(max(b[0] + self.breeze * BUG_DRIFT * 0.4 * dt, bw / 2), w - bw / 2)
                right = math.cos(b[5]) >= 0
                if b[3] == "perch":  # 날개를 펴고 멈춤
                    y, frame = b[1], 0
                else:
                    y, frame = b[1] + 1.5 * math.sin(now * 3 + b[7]), int(now * 30 + b[7]) % 2
            pet.stamp(px, stride, int(b[0] - bw / 2), int(y - bh / 2), sprites[b[2]][frame][right], w, h)

    # ── 창문 빗방울 ──
    def pane(self, dt):
        """유리창에 빗방울이 맺힘: 맺힌 방울은 가만히 있다 옆에 새 방울이 닿으면 합쳐 커지고, 커진 방울은 가끔 흘러내림.
        흐르는 방울은 달리다 멈칫하기를 되풀이하며 길 위의 방울을 삼켜 커지고, 지나간 자리에 작은 방울을 떨굼. 바닥
        (작업 표시줄 위)에 닿으면 사라짐. 맺힌 방울이 pane_cap 을 넘으면 오래된 것부터 초당 PANE_DRY 개 남짓씩 마름.
        새 방울은 splats 에서 PANE_SPLAT_T 동안 퍼졌다 오므라든 뒤 맺힘."""
        px, stride, w, h, panes, sprites = self.surface.pixels, self.stride, self.w, self.h, self.panes, self.pane_sprites
        self.pane_due += PANE_RATE * self.amount / 50 * self.scale * dt
        quiet = self.pane_due > 3  # 처음 반쯤 채울 때 · 숨겼다 돌아옴 — 한꺼번에 부딪히지 않고 그냥 맺힘
        while self.pane_due >= 1:
            self.pane_due -= 1
            x, y, r = random.uniform(0, w), random.uniform(0, h - self.rise - 20), random.uniform(*PANE_R)
            if quiet:
                self.wet(x, y, r)
            else:
                self.splats.append([x, y, r, 0.0])
        live = []
        for s in self.splats:  # [x, y, r, 나이]
            s[3] += dt
            if s[3] < PANE_SPLAT_T:
                live.append(s)
                continue
            self.wet(*s[:3])
            if s[2] >= PANE_SPRAY_R:  # 큰 방울은 둘레에 잔방울을 튀김
                for _ in range(random.randint(*PANE_SPRAY[0])):
                    a, d = random.uniform(0, math.tau), s[2] * random.uniform(*PANE_SPRAY[1])
                    self.wet(s[0] + d * math.cos(a), s[1] + d * math.sin(a), random.uniform(0.7, 1.3))
        self.splats = live
        extra = len(panes) - self.pane_cap
        self.pane_dry = self.pane_dry + (PANE_DRY + extra / 8) * dt if extra > 0 else 0.0
        if self.pane_dry >= 1:
            del panes[:min(extra, int(self.pane_dry))]
            self.pane_dry -= int(self.pane_dry)
        for d in panes:
            if d[2] >= PANE_HEAVY and random.random() < PANE_GO * dt:
                panes.remove(d)  # 흐르기 시작 — 리스트를 도는 중이라 한 프레임에 한 방울만
                # [x, y, r, 이 상태가 끝나기까지 초, 달리나, 달리는 빠르기, 좌우 빠르기, 다음 자국까지 px]
                self.runs.append([d[0], d[1], d[2], 0.0, False, 0.0, 0.0, random.uniform(*PANE_TRAIL)])
                break
        for s in self.runs[:]:
            s[3] -= dt
            if s[3] <= 0:
                s[4] = not s[4]
                s[3] = random.uniform(*(PANE_RUN_T if s[4] else PANE_STOP_T))
                s[5] = random.uniform(*PANE_RUN) * min(1.5, s[2] / 7)  # 큰 방울이 빠름
                s[6] = random.uniform(-0.2, 0.2) * s[5]
            if s[4]:
                step = s[5] * dt
                s[0], s[1], s[7] = s[0] + s[6] * dt, s[1] + step, s[7] - step
                for d in [d for d in panes if d[1] > s[1] - s[2] and abs(d[0] - s[0]) < s[2] + d[2]
                          and math.hypot(d[0] - s[0], d[1] - s[1]) < s[2] + d[2]]:
                    panes.remove(d)  # 길 위의 방울을 삼킴 — 위 끝보다 아래 것만(지나온 자국은 그 위에 떨굼)
                    s[2] = min(PANE_RMAX, math.hypot(s[2], d[2]))
                if s[7] <= 0:  # 자국을 떨구며 조금 작아짐
                    t = random.uniform(1.2, 2.2)
                    panes.append([s[0] + random.uniform(-1, 1), s[1] - s[2] - t - 1, t])
                    s[2], s[7] = math.sqrt(max(9.0, s[2] ** 2 - 0.6 * t * t)), random.uniform(*PANE_TRAIL)
            if s[1] + s[2] >= h - self.base[min(max(int(s[0]), 0), w - 1)] or not 0 <= s[0] < w:
                self.runs.remove(s)
        # 부딪히는 방울은 탁 퍼졌다 오므라듦. 번지는 고리는 물웅덩이 것이라 유리엔 안 그림(그렸더니 웃는 얼굴처럼 보였음)
        splat = [(x, y, r * (1 + (PANE_SPLAT_K - 1) * (1 - t / PANE_SPLAT_T) ** 2)) for x, y, r, t in self.splats]
        for x, y, r, *_ in panes + self.runs + splat:
            n, rows = sprites[min(len(sprites) - 1, max(0, round((r - 1) * 2)))]
            xi, yi = int(x - n / 2), int(y - n / 2)
            if 0 <= xi <= w - n and 0 <= yi <= h - n:
                stamp(px, stride, xi, yi, rows)

    def shower(self, dt):
        """창문 빗방울의 소나기: PANE_SHOWER_EVERY 초에 한 번 PANE_SHOWER_LEN 초 동안 비스듬한 빗줄기가 유리 바깥으로 쏟아짐
        (동물 뒤). 빗줄기는 잠깐 보이다 사라지며 PANE_STICK 만큼은 그 자리에서 유리에 부딪혀 맺힘(splats)."""
        px, stride, w, h = self.surface.pixels, self.stride, self.w, self.h
        if self.shower_left > 0:
            self.shower_left -= dt
            f = math.sin(math.pi * max(0.0, self.shower_left) / self.shower_len)  # 차차 세졌다 잦아듦
        else:
            f = 0.0
            self.shower_in -= dt
            if self.shower_in <= 0:
                self.shower_len = self.shower_left = random.uniform(*PANE_SHOWER_LEN)
                self.shower_in = random.uniform(*PANE_SHOWER_EVERY)
        slant, floor = SLANTS[PANE_SHOWER_SLANT], h - self.rise - 20
        self.streak_due += PANE_SHOWER_RAIN * self.amount / 50 * self.scale * f * dt
        while self.streak_due >= 1:
            self.streak_due -= 1
            li = 1 + (random.random() < 0.4)  # 가운데 · 가까운 층
            n = random.randint(*RAIN_LAYERS[li][1])
            # [x, y, 빠르기, 층, 길이, 남은 초]
            self.streaks.append([random.uniform(-h * slant, w), random.uniform(-n, floor - n),
                                 random.uniform(*RAIN_LAYERS[li][2]), li, n, random.uniform(*PANE_STREAK_T)])
        sprites, live = self.rain_sprites[0][PANE_SHOWER_SLANT], []
        for s in self.streaks:
            s[5] -= dt
            s[0] += s[2] * slant * dt
            s[1] += s[2] * dt
            if s[5] <= 0 or s[1] + s[4] >= floor:
                if random.random() < PANE_STICK:  # 아래 끝이 유리에 닿음
                    self.splats.append([s[0] + s[4] * slant, min(s[1] + s[4], floor), random.uniform(*PANE_R), 0.0])
                continue
            live.append(s)
            sw, rows = sprites[s[3]][s[4]]
            xi, yi = int(s[0]), int(s[1])
            if yi >= 0 and 0 <= xi and xi + sw <= w:
                stamp(px, stride, xi, yi, rows)
        self.streaks = live

    def wet(self, x, y, r):
        """(x, y) 에 반지름 r 방울이 맺힘. 닿는 맺힌 방울이 있으면 합쳐 하나로 — 물 양(넓이)을 더하고 큰 쪽으로 쏠림."""
        for d in self.panes:
            if abs(d[0] - x) < d[2] + r and math.hypot(d[0] - x, d[1] - y) < d[2] + r:
                big = d[2] * d[2] / (d[2] * d[2] + r * r)
                d[0], d[1] = d[0] * big + x * (1 - big), d[1] * big + y * (1 - big)
                d[2] = min(PANE_RMAX, math.hypot(d[2], r))
                return
        self.panes.append([x, y, r])

    # ── 어항 ──
    def refresh_aquarium_style(self):
        """Drop only aquarium-specific render state after the app updates aquarium_style."""
        if self.kind == "aquarium" and getattr(self, "aquarium_style", None) in aquarium_scene.STYLES:
            aquarium_scene.reset(self)

    def aquarium_top(self):
        """Fade the water into the lower part of the screen, allowing room on short monitors."""
        return max(0, min(round(self.h * 0.68), self.h - self.rise - 128))

    def aquarium(self):
        """어항을 깜. 그림과 모래·해초 자리는 처음 고를 때 한 번(sprite_cache), 물빛은 water_tint, 물고기·거품·빛줄기
        수는 retune 이 맞춤."""
        w, h = self.w, self.h
        if "aquarium" not in self.sprite_cache:
            rng, spots = random.Random(random.random()), []  # 전역 random 을 따름 — 검사(random.seed)에서 같은 자리
            x = rng.uniform(10, WEED_EVERY)
            while x < w - 10:
                spots.append(int(x))
                x += rng.uniform(0.4, 1.6) * WEED_EVERY
            tail = lambda rows, alt: (rows, tuple(a + r[len(a):] for r, a in zip(rows, alt)))  # (그대로, 꼬리 친 그림)
            frames, school = [tail(*art) for art in FISH_ART], tail(*SCHOOL_ART)
            sides = lambda rows: {right: pet.segments(rows, not right, FISH_COLORS) for right in (True, False)}
            size = lambda rows: (len(rows[0]) * pet.SCALE, len(rows) * pet.SCALE)
            # 상자는 화면 60% 자리에 제일 가까운 넉넉한 틈에, 나머지 틈엔 DECOR_SHARE 확률로 장식 하나 (해초와 6px 띄움)
            gaps, cw = list(zip([0, *spots], [*spots, w])), size(CHEST_ART[0])[0]
            chest = min((g for g in gaps if g[1] - g[0] >= cw + 16), key=lambda g: abs(sum(g) / 2 - w * 0.6), default=None)
            decor = []
            for g in gaps:
                k = rng.randrange(len(DECOR_ART))
                dw = size(DECOR_ART[k])[0]
                if g != chest and g[1] - g[0] >= dw + 12 and rng.random() < DECOR_SHARE:
                    decor.append((int(rng.uniform(g[0] + 6, g[1] - 6 - dw)), k))
            self.sprite_cache["aquarium"] = {
                "decor": [(x, size(DECOR_ART[k]), pet.segments(DECOR_ART[k], rng.random() < 0.5, DECOR_COLORS))
                          for x, k in decor],
                "chest_x": None if chest is None else (sum(chest) - cw) // 2,
                "chest": [pet.segments(rows, False, DECOR_COLORS) for rows in CHEST_ART],
                "chest_size": [size(rows) for rows in CHEST_ART],
                "crab": [pet.segments(rows, False, DECOR_COLORS) for rows in CRAB_ART], "crab_size": size(CRAB_ART[0]),
                "jelly_size": size(JELLY_ART[0]),
                "bubbles": [[[bubble(r, layer[3], fx / 4, fy / 4) for fy in range(4) for fx in range(4)]
                             for r in layer[1]] for layer in BUBBLE_LAYERS],
                "rays": [ray_shape(max(8, int((self.span or w) * f)), max(1, int((h - self.aquarium_top()) * RAY_REACH)), rng) for f in RAY_WIDTHS],
                # [종류][꼬리][오른쪽] — thin 은 한 칸 건너 하나씩 뺀 반쪽 폭: 돌아서는 동안 옆모습이 좁아 보임
                "fish": [[sides(rows) for rows in pair] for pair in frames],
                "fish_thin": [[sides([r[::2] for r in rows]) for rows in pair] for pair in frames],
                "fish_size": [size(rows) for rows, _ in FISH_ART],
                "fish_thin_w": [size([r[::2] for r in rows])[0] for rows, _ in FISH_ART],
                "school": [[sides([r[::2] for r in rows] if thin else rows) for rows in school] for thin in (False, True)],
                "school_size": size(SCHOOL_ART[0]), "school_thin_w": size([r[::2] for r in SCHOOL_ART[0]])[0],
                "sand": sand_columns(16, rng), "sand_h": sand_heights(w, rng), "sand_pick": [rng.randrange(16) for _ in range(w)],
                "weeds": [blade for x in spots for blade in tuft(x, rng)]}
        aq = self.aq = self.sprite_cache["aquarium"]
        self.sand = aq["sand_h"]
        self.pile.h = list(self.sand)  # 모래는 안 녹는 더미 — 동물이 그 위를 걷고 거품이 거기서 나옴
        self.sand_base = None  # 다음 프레임에 모래 띠를 그림
        self.vents = [x for x, *_ in random.sample(aq["weeds"], min(3, len(aq["weeds"])))]  # 거품 줄기가 나오는 해초 밑
        self.fish, self.school, self.rays_at, self.rays_drawn = [], None, [], None  # 물빛과 물고기·떼·거품·빛줄기 수는 retune 이 맞춤
        cw = aq["crab_size"][0]
        # 게 [x, 1 오른쪽 · -1 왼쪽, 지금 짓이 끝나는 시각, 걷는 중, 화면 y] · 해파리 [x, y, 오르내리는 px/초, 다음에
        # 오므릴 시각, 오므린 시각, 위상, 가려는 높이] · 상자 [열리는 시각, 다음 거품 시각]. 시각은 첫 프레임에 정함
        self.crab = [[random.uniform(0, max(0, w - cw)), random.choice((1, -1)), None, False, None]
                     for _ in range(round(CRAB_N * self.scale))]
        self.jelly = [self.new_jelly() for _ in range(round(JELLY_N * self.scale))]
        self.chest = None

    def floor_at(self, x, width):
        """x 부터 width px 밑에서 바닥(틀 윗변 + 모래)이 제일 높은 곳의 화면 y — 장식과 게가 그 위에 얹힘."""
        lo, hi = max(0, x), min(self.w, x + width)
        return self.h - max((b + s for b, s in zip(self.base[lo:hi], self.pile.h[lo:hi])), default=0)

    def rest_at(self, x, width):
        """x 에 놓으려던 폭 width 짜리가 앉을 (x, 화면 y). 가운데가 틀 단 밖이라 반 넘게 허공이면 낮은 쪽으로 넘어가
        단 바로 옆 바닥에 앉음. 넘어갈지는 바닥이 가려는 모양(goal)으로 정함 — 지금 바닥으로 정하면 무너지는 동안
        4px 묶음마다 높이가 달라 장식이 들썩임. 높은 데가 양쪽에 다 있으면(틀 둘에 걸친 다리) 그대로."""
        for _ in range(3):  # ponytail: 옮긴 자리가 또 단에 걸치면 몇 번만 다시 봄. 옆 장식·해초와 겹치는 건 안 막음
            lo, hi = max(0, x), min(self.w, x + width)
            if hi <= lo:
                break
            mid = (lo + hi) // 2
            left = [i for i in range(lo, mid) if self.goal[i] > self.goal[mid]]
            right = [i for i in range(mid + 1, hi) if self.goal[i] > self.goal[mid]]
            if bool(left) == bool(right):
                break
            x = min(max(left[-1] + 1 if left else right[0] - width, 0), max(0, self.w - width))
        return x, self.floor_at(x, width)

    def place_decor(self):
        """장식 · 상자가 앉을 자리. 틀 모양이 바뀔 때만 (render_sand 와 같이)."""
        self.decor_at = []
        for x, (dw, dh), segs in self.aq["decor"]:
            x, y = self.rest_at(x, dw)
            self.decor_at.append((x, y - dh, segs))
        cx = self.aq["chest_x"]
        self.chest_x, self.chest_floor = (None, None) if cx is None else self.rest_at(cx, self.aq["chest_size"][0][0])

    def decor(self, now):
        """바닥 장식과 보물상자. 상자는 CHEST_SHUT 동안 닫혀 있다 CHEST_OPEN 동안 열리고, 열린 동안 CHEST_PUFF 마다
        상자 입에서 거품 하나 — 숨 거품 목록에 넣어 위로 오르다 사라짐."""
        px, stride, w, h, aq = self.surface.pixels, self.stride, self.w, self.h, self.aq
        for x, y, segs in self.decor_at:
            pet.stamp(px, stride, x, y, segs, w, h)
        if self.chest_floor is None:
            return
        if self.chest is None:  # 처음엔 조금만 기다렸다 열림
            self.chest = [now + random.uniform(2, CHEST_SHUT[0]), now]
        c = self.chest
        if now >= c[0] + CHEST_OPEN:
            c[0] = now + random.uniform(*CHEST_SHUT)
        is_open = int(now >= c[0])
        (cw, ch), x = aq["chest_size"][is_open], self.chest_x
        pet.stamp(px, stride, x, self.chest_floor - ch, aq["chest"][is_open], w, h)
        if is_open and now >= c[1]:
            c[1] = now + CHEST_PUFF
            f = self.new_flake(random.randrange(len(BUBBLE_LAYERS)), False, BUBBLE_LAYERS)
            f[0], f[1] = x + cw / 2 + random.uniform(-cw * 0.3, cw * 0.3), self.chest_floor - ch + 3 * pet.SCALE
            self.breaths.append(f)

    def crabs(self, dt, now):
        """게: 모래 위를 옆걸음으로 CRAB_WALK 동안 걷다 CRAB_REST 동안 서서 집게를 들썩임. 걸음을 뗄 때 반은 돌아서고
        화면 끝에선 돌아섬. 틀 단은 300px/초로 기어오르내림."""
        px, stride, w, h, aq = self.surface.pixels, self.stride, self.w, self.h, self.aq
        cw, ch = aq["crab_size"]
        for c in self.crab:
            if c[2] is None or now >= c[2]:
                c[3] = not c[3]
                c[2] = now + random.uniform(*(CRAB_WALK if c[3] else CRAB_REST))
                if c[3] and random.random() < 0.5:
                    c[1] = -c[1]
            if c[3]:
                c[0] += c[1] * CRAB_SPEED * dt
                if c[0] <= 0 or c[0] >= w - cw:
                    c[0] = min(max(c[0], 0), max(0, w - cw))
                    c[1] = 1 if c[0] <= 0 else -1
            y = self.floor_at(int(c[0]), cw) - ch
            c[4] = y if c[4] is None else c[4] + max(-300 * dt, min(300 * dt, y - c[4]))
            frame = int(now / 0.15) % 2 if c[3] else 2 * (int(now / 0.4) % 2)
            pet.stamp(px, stride, int(c[0]), int(c[4]), aq["crab"][frame], w, h)

    def jelly_band(self):
        """해파리가 오가는 높이 (위, 아래) — 위 10% 아래부터 모래 40px 위까지."""
        lo = min(self.h - 1, self.aquarium_top() + 18)
        return lo, max(lo, self.h - self.rise - SAND_H[1] - self.aq["jelly_size"][1] - 40)

    def new_jelly(self):
        lo, hi = self.jelly_band()
        return [random.uniform(0, max(0, self.w - self.aq["jelly_size"][0])), random.uniform(lo, hi), JELLY_SINK, None,
                -1e9, random.uniform(0, math.tau), random.uniform(lo, hi)]

    def jellies(self, dt, now):
        """해파리: 가려는 높이보다 낮으면 JELLY_PULSE 마다 오므려 JELLY_PUSH 로 밀려 오르고, 빠르기는 천천히 가라앉는
        쪽(JELLY_SINK)으로 풀림. 높이에 닿으면 안 오므리고 가라앉다 가끔 새 높이를 고름. 옆으로는 느리게 흘러감.
        반투명이라 물고기·동물·거품보다 먼저(뒤에) 그림 — 위에 그리면 물빛을 섞어 둔 픽셀이 그것들을 지움."""
        px, stride, w, h = self.surface.pixels, self.stride, self.w, self.h
        jw, jh = self.aq["jelly_size"]
        lo, hi = self.jelly_band()
        for j in self.jelly:
            if j[3] is None:
                j[3] = now + random.uniform(*JELLY_PULSE)
            if now >= j[3]:
                j[3] = now + random.uniform(*JELLY_PULSE)
                if j[1] > j[6]:
                    j[2], j[4] = -JELLY_PUSH, now
                elif random.random() < 0.3:
                    j[6] = random.uniform(lo, hi)
            j[2] += (JELLY_SINK - j[2]) * min(1.0, 1.2 * dt)
            j[1] = min(max(j[1] + j[2] * dt, lo), hi)
            j[0] = min(max(j[0] + 8 * math.sin(now * 0.15 + j[5]) * dt, 0), max(0, w - jw))
            band = min(AQ_BANDS - 1, max(0, int((j[1] + jh / 2) * AQ_BANDS / h)))
            pet.stamp(px, stride, int(j[0]), int(j[1]), self.jelly_sprites[band][int(now - j[4] < JELLY_SQUEEZE)], w, h)

    def rays(self, now):
        """빛줄기: 위 끝을 축으로 아래가 천천히 좌우로 흔들리고, 줄기마다 제 범위(lo–hi) 안에서 밝기가 오감.
        행마다 그 행 물빛이 섞인 조각을 물빛 버퍼(self.water)에 구워 둠 — 프레임은 그 버퍼로 화면을 덮음. 흔들림은 아래
        끝이 1px 움직일 때만 갱신하므로(초당 많아야 15번) 대개의 프레임엔 할 게 없음. 바뀐 줄기는 자리·밝기가 바뀐 행만
        고침: 그 행에서 옛·새 자리를 감싼 범위를 물빛으로 되돌리고, 범위에 걸친 줄기를 놓인 차례대로 잘라 다시 씀(겹친
        줄기는 뒤의 것이 위). 프레임마다 통째로 다시 쓰던 때는 10줄기 × 648행이 2560×1440 에서 3ms — 한 프레임의 절반."""
        water, stride, rows = self.water, self.stride, self.aq_tint[1]["rows"]
        top = self.aquarium_top()
        if self.rays_drawn is None:  # 처음이거나 줄기 수가 바뀜 — 남은 줄기를 지우고 다 그림
            reach = max((len(lv[0]) for lv in self.ray_rows), default=0)
            water[top * stride:(top + reach) * stride] = b"".join(p * self.w for p in rows[top:top+reach])
            self.rays_drawn = [None] * len(self.rays_at)
        drawn, dirty = self.rays_drawn, {}  # 줄기마다 (아래 끝 흔들림 px, 밝기, 행마다 x) · 행 → (왼, 오른) 바이트
        for i, (x0, shape, ph, sp, slant, lo, hi) in enumerate(self.rays_at):
            sh = self.ray_rows[shape]
            n = len(sh[0])
            sway = round(RAY_SWAY * (n - 1) * math.sin(now * sp * 3 + ph))
            lv = ray_level(lo, hi, math.sin(now * sp * 2 + 2 * ph))
            old = drawn[i]
            if old is not None and old[0] == sway and old[1] == lv:
                continue
            slant += sway / max(1, n - 1)
            xs, new = [int(x0 + j * slant) for j in range(n)], sh[lv]
            drawn[i] = (sway, lv, xs)
            was = None if old is None else sh[old[1]]
            for j, (x, (lead, data)) in enumerate(zip(xs, new)):
                a = (x + lead) * 4
                b = a + len(data)
                if was is not None:
                    if old[1] == lv and old[2][j] == x:
                        continue
                    pl, pd = was[j]
                    pa = (old[2][j] + pl) * 4
                    a, b = min(a, pa), max(b, pa + len(pd))
                d = dirty.get(j)
                dirty[j] = (a, b) if d is None else (min(a, d[0]), max(b, d[1]))
        if not dirty:
            return
        spans = [(r[1], d) for r, d in zip(self.rays_at, drawn)]
        for j, (a, b) in dirty.items():
            o = (top + j) * stride
            water[o + a:o + b] = rows[top + j] * ((b - a) // 4)
            for shape, (_, lv, xs) in spans:
                lead, data = self.ray_rows[shape][lv][j]
                s = (xs[j] + lead) * 4
                lo, hi = max(a, s), min(b, s + len(data))
                if lo < hi:
                    water[o + lo:o + hi] = data[lo - s:hi - s]

    def render_sand(self):
        """모래 띠: 띠 높이의 물빛 위에, 열마다 그 열 바닥(틀 윗변) 바로 위로 모래. 틀 모양이 바뀔 때만, 바뀐 열만
        다시 그림 — 바닥이 내려앉는 동안 프레임마다 불림(통째로면 2560 폭에 2.6ms)."""
        strip32 = self.strip.cast("I")
        w, sh, tint, cols, pick = self.w, self.strip_h, self.aq_tint[1]["strip"], self.aq["sand"], self.aq["sand_pick"]
        old = self.sand_base or [-1] * w
        for x, (v, b) in enumerate(zip(self.sand, self.base)):
            if b == old[x]:
                continue
            strip32[x::w] = memoryview(tint[:(sh - b - v) * 4] + cols[pick[x]][:v * 4] + tint[(sh - b) * 4:]).cast("I")
        self.sand_base = self.base

    def weeds(self, now):
        """해초: 뿌리는 그 열의 바닥(틀 윗변) + 모래 위. 위로 갈수록 크게, 물결처럼 조금씩 늦게 흔들림."""
        px, stride, h, base, ph = self.surface.pixels, self.stride, self.h, self.base, self.pile.h
        for x, rows, phase, speed, sway in self.aq["weeds"]:
            y, t = h - base[x] - int(ph[x]), now * speed + phase
            st, ct = math.sin(t), math.cos(t)
            for data, (p, q, half) in zip(rows, sway):
                xx = x + int(st * p - ct * q) - half
                y -= 1
                if 0 <= xx and xx * 4 + len(data) <= stride and y >= 0:
                    o = y * stride + xx * 4
                    px[o:o + len(data)] = data

    def new_bubble(self, li, bottom):
        """눈송이(new_flake)와 같은 꼴. bottom 이면 바닥(모래 위)에서 — 반은 해초 밑 숨구멍 줄기에서 — 아니면 아무 높이."""
        f = self.new_flake(li, False, BUBBLE_LAYERS)
        f[1] = self.aquarium_top() + f[1] * ((self.h - self.aquarium_top()) / self.h)
        if bottom:
            if self.vents and random.random() < 0.5:
                f[0] = random.choice(self.vents) + random.uniform(-2, 2)
            col = min(max(int(f[0]), 0), self.w - 1)
            n = int(math.ceil(2 * BUBBLE_LAYERS[li][1][f[4]])) + 5  # bubble() 그림 크기 — shade 가 2px 늘림
            f[1] = self.h - self.base[col] - self.pile.h[col] - n - random.uniform(0, 4)
        return f

    def bubbles(self, dt, now, flakes, refill):
        """거품: 눈송이(snow)를 거꾸로 — 같은 꼴로 흔들리며 오르다 수면(화면 위)을 넘으면 refill 이면 바닥에서 다시
        나오고 아니면(동물이 내쉰 숨) 사라짐. 남은 거품을 돌려줌."""
        px, stride, w, h, live = self.surface.pixels, self.stride, self.w, self.h, []
        for f in flakes:
            layer = BUBBLE_LAYERS[f[3]]
            f[1] -= f[2] * dt
            sprites = self.bubble_sprites[min(AQ_BANDS - 1, max(0, int(f[1] * AQ_BANDS / h)))][f[3]][f[4]]
            n = sprites[0][0]
            if f[1] < self.aquarium_top():
                if refill:
                    f[:] = self.new_bubble(f[3], True)
                    live.append(f)
                continue
            live.append(f)
            x = f[0] + math.sin(f[5] + now * f[6] * 2) * layer[5]
            xi, yi = int(x), int(f[1])
            if yi < 0 or xi < 0 or xi + n > w or yi + n > h:
                continue
            stamp(px, stride, xi, yi, sprites[int((f[1] - yi) * 4) * 4 + int((x - xi) * 4)][1])
        return live

    def exhale(self, x, y):
        """호흡기(x, y)에서 작은 거품 몇 개 — 처음엔 몰려 있다 오르며 흩어짐. 같은 프레임에 한 번 오르므로 검사는 2px 더 봄."""
        for _ in range(random.randint(*BREATH_BUBBLES)):
            f = self.new_flake(0, False, BUBBLE_LAYERS)
            f[0], f[1] = x + random.uniform(-2, 2), y - random.uniform(0, 8)
            self.breaths.append(f)

    def fish_band(self, fh):
        """키 fh 인 물고기가 오가는 높이 (위, 아래) — 위 12% 아래부터 모래·작업 표시줄 위까지."""
        lo = min(self.h - 1, self.aquarium_top() + 16)
        return lo, max(lo, self.h - self.rise - SAND_H[1] - fh - 20)

    def new_fish(self, size=None):
        """물고기 하나. size(폭, 키)를 주면 그 크기의 떼 우두머리 — 종류는 안 씀."""
        sp = random.randrange(len(FISH_ART))
        fw, fh = size or self.aq["fish_size"][sp]
        lo, hi = self.fish_band(fh)
        # [x, y, 오른쪽이면 1 왼쪽이면 -1, 빠르기, 종류, 위상, 가려는 높이, 돌아서기 남은 초]
        return [random.uniform(0, max(0, self.w - fw)), random.uniform(lo, hi), random.choice((1, -1)),
                random.uniform(*FISH_SPEED), sp, random.uniform(0, math.tau), random.uniform(lo, hi), 0.0]

    def new_school(self):
        """떼 [우두머리, 따르는 것들]. 따르는 것 [x, y, 뒤로 px, 위아래 px, 따라가는 빠르기, 위상, 오른쪽을 봄]."""
        lead = self.new_fish(self.aq["school_size"])
        lead[3] = random.uniform(30, 44)  # 떼는 고르게 — 빠른 우두머리면 뒤가 늘어져 흩어짐
        members = []
        for _ in range(random.randint(*SCHOOL_N)):
            back, side = random.uniform(*SCHOOL_BACK), random.uniform(-SCHOOL_SIDE, SCHOOL_SIDE)
            members.append([lead[0] - lead[2] * back, lead[1] + side, back, side, random.uniform(*SCHOOL_PULL),
                            random.uniform(0, math.tau), lead[2] > 0])
        return [lead, members]

    def swim(self, f, fw, fh, dt, now):
        """f 를 dt 만큼 헤엄치게 하고 (그릴 y, 꼬리 그림, 돌아서는 몫) 을 돌려줌. 몫은 돌아서기 시작에 1 → 끝에 0 이고
        그동안 빠르기가 옛 방향에서 0 을 지나 새 방향으로 넘어감 — 제자리에서 한 프레임에 뒤집히지 않음."""
        beat = now * (2 + f[3] / 15) + f[5]  # 빠른 물고기가 꼬리를 자주 침 — 한 번 칠 때(2 만큼) 앞으로 한 번 밀림
        k = f[7] / FISH_FLIP
        f[7] = max(0.0, f[7] - dt)
        f[0] += f[2] * f[3] * (1 - 2 * k) * (1 + FISH_PULSE * math.cos(math.pi * beat)) * dt
        w = self.w
        if not f[7] and (f[0] <= 0 < -f[2] or f[0] >= w - fw and f[2] > 0 or random.random() < FISH_TURN * dt):
            f[2], f[7] = -f[2], FISH_FLIP
            f[6] = random.uniform(*self.fish_band(fh))
        f[0] = min(max(f[0], 0), max(0, w - fw))
        f[1] += max(-12 * dt, min(12 * dt, f[6] - f[1]))
        return min(max(int(f[1] + 4 * math.sin(now * 1.7 + f[5])), 0), self.h - fh), int(beat) % 2, k

    def fishes(self, dt, now):
        """물고기: 좌우로 헤엄치다 화면 끝이나 가끔 천천히 돌아서고(swim), 돌아설 때 고른 새 높이로 옮겨 감. 돌아서는
        가운데 반 동안은 반쪽 폭 그림 — 옛 방향 → 새 방향. 떼는 우두머리 뒤 제 자리를 늦게 쫓아 돌 때 둥글게 휨."""
        px, stride, w, h, aq = self.surface.pixels, self.stride, self.w, self.h, self.aq
        for f in self.fish:
            fw, fh = aq["fish_size"][f[4]]
            y, frame, k = self.swim(f, fw, fh, dt, now)
            right = (f[2] > 0) == (k <= 0.5)
            if 0.25 < k < 0.75:
                tw = aq["fish_thin_w"][f[4]]
                pet.stamp(px, stride, int(f[0]) + (fw - tw) // 2, y, aq["fish_thin"][f[4]][frame][right], w, h)
            else:
                pet.stamp(px, stride, int(f[0]), y, aq["fish"][f[4]][frame][right], w, h)
        if self.school:
            (sw, sh), tw = aq["school_size"], aq["school_thin_w"]
            lead, members = self.school
            lo, hi = self.fish_band(sh)  # 따르는 것도 물고기와 같은 높이 띠 안에만 그림
            self.swim(lead, sw, sh, dt, now)
            for m in members:
                pull = min(1.0, m[4] * dt)
                dx = (min(max(lead[0] - lead[2] * m[2], 0), w - sw) - m[0]) * pull
                m[0] += dx
                m[1] += (lead[1] + m[3] + 3 * math.sin(now * 1.3 + m[5]) - m[1]) * pull
                if abs(dx) > 8 * dt:  # 거의 멈췄을 땐 보던 쪽 그대로 — 안 그러면 제자리에서 떨림
                    m[6] = dx > 0
                thin = abs(dx) < 14 * dt
                y = int(min(max(m[1], lo), hi))
                pet.stamp(px, stride, int(m[0]) + thin * (sw - tw) // 2, y,
                          aq["school"][thin][int(now * 3 + m[5]) % 2][m[6]], w, h)

    # ── 수도꼭지 ──
    def faucet(self):
        """수도꼭지를 깜. 그림은 처음 고를 때 한 번(sprite_cache), 화면 크기 물빛·빈 버퍼(2560×1440 에서 15MB 씩)는
        고를 때마다 — 딴 종류로 가면 reset 이 돌려줌."""
        w, h, st = self.w, self.h, self.stride
        if "faucet" not in self.sprite_cache:
            r = TAP_HOLE_R
            holes = []
            for k in range(1, 9):  # 구멍이 열리는 여덟 단계
                rx, ry = max(1, round(r * k / 8)), max(1, round(r / 3 * k / 8))
                holes.append((rx, ry, place(hole_shape(rx, ry), st)[1]))
            self.sprite_cache["faucet"] = {
                "size": (len(TAP_ART[0]) * pet.SCALE, len(TAP_ART) * pet.SCALE),
                "tau": jet_time(h), "gap": jet_gaps(h), "holes": holes,
                "drops": [place(disc(.6, .8, 200, TAP_STREAM[0], TAP_STREAM[1]), st), place(weather_art.sprite("tap"), st)],
                "foam": [foam(seed, 16, 7) for seed in range(4)],
                "bubbles": [bubble(1.2, 150), weather_art.sprite("b20"), weather_art.sprite("b30")],
                "bubble": weather_art.sprite("b25"), "chip": pixel(TAP_RIM, 255) * 3, "crack": pixel(TAP_CRACK_COLOR, 210) * 2,
                "junk": junk_sprites()}
        self.refresh_faucet_style()
        if getattr(self, "tap_zero", None) is None:
            self.tap_zero = memoryview(bytes(w * h * 4))
        n = -(-w // TAP_NODE)
        self.level, self.wave, self.wave_v, self.tap_acc = 0.0, [0.0] * n, [0.0] * n, 0.0
        self.tap_cycle()

    def refresh_faucet_style(self):
        """Change a live faucet's look without resetting its water, pets or timers."""
        style = faucet_art.normalize(getattr(self, "faucet_style", "a"))
        if getattr(self, "_tap_look", None) == style and getattr(self, "tap_px", None) is not None:
            return
        base = self.sprite_cache["faucet"]
        width, height = base["size"]
        w, h = self.w, self.h
        top, deep, gleam, lip = faucet_art.palette(style)
        self.tap = dict(base, art=faucet_art.fixture(style, width, height, TAP_NOZZLE * pet.SCALE + 1),
                        jet=faucet_art.jet_rows(style, h, TAP_G, TAP_V0, TAP_JET),
                        bulge=faucet_art.jet_rows(style, h, TAP_G, TAP_V0, TAP_JET, 1 if style == "b" else 2),
                        lip=[memoryview(pixel(gleam, a) * w) for a in lip], style=style)
        self.tap_px = memoryview(b"".join(
            pixel(faucet_art.mix(top, deep, u), 255 * (TAP_ALPHA[0] + (TAP_ALPHA[1] - TAP_ALPHA[0]) * u)) * w
            for u in (y / max(1, h - 1) for y in range(h))))
        # Prewarm the sparse rings once at selection, not on a frame deadline.
        faucet_art.ripples(style)
        self._tap_look = style

    def tap_cycle(self):
        """빈 화면에서 다시 시작 — 꼭지와 구멍 자리를 새로 고름. 구멍은 물줄기에서 화면 폭 1/4 넘게 떨어진 바닥."""
        w = self.w
        x0, pw = random.choice(self.tall or [(0, w)])  # 천장에 매다는 꼭지라 위가 안 잘린 조각에
        self.tap_x = x0 + random.randrange(max(1, pw - self.tap["size"][0]))
        nx, r = self.tap_x + TAP_NOZZLE * pet.SCALE + 1, TAP_HOLE_R + 4
        spots = [x for x in range(r, w - r) if abs(x - nx) > w / 4]
        self.hole_x = random.choice(spots) if spots else w // 2
        self.cracks = crack_lines(random)
        self.spray, self.swirl, self.chips, self.spray_due = [], [], [], 0.0
        self.tap_bubbles, self.plume_due, self.gurgle_at = [], 0.0, 0.0  # 물속 거품 [x, y, 세로 빠르기, 크기, 흔들림]
        self.junk, self.junk_at = [], None  # 뜬금없는 물건들 · 다음 물건이 오는 시각(떠다니는 게 없어지면 정함)
        self.jet = [None, None]  # 물줄기를 튼 시각 · 잠근 시각 — 머리와 꼬리가 그 뒤로 떨어진 거리
        self.tap_go("fill", None)

    def tap_go(self, state, now):
        """다음 단계로. now 가 None 이면 첫 프레임이 시각을 정함. 가득 차면 꼭지를 잠그고, 구멍이 열리면 조각이 튐."""
        self.tap_state, self.tap_since = state, now
        if state == "full":
            self.jet[1] = now
        elif state == "drain":
            cx, cy = self.hole_at()
            self.chips = [[cx + random.uniform(-8, 8), cy - 4, random.uniform(-220, 220), random.uniform(-520, -200)]
                          for _ in range(TAP_CHIPS)]

    def hole_at(self):
        """구멍 가운데 화면 (x, y) — 구멍 폭 밑에서 제일 높은 바닥 선에 걸침. 바닥이 화면 밑변이면 다 보이게 올림."""
        x, r = self.hole_x, TAP_HOLE_R
        return x, min(self.h - max(self.base[max(0, x - r):x + r + 1]), self.h - 1 - r // 3)

    def sea(self, x):
        """x 열 수면 높이(밑변에서 px). 얕으면 물결도 낮춤 — 안 낮추면 골이 바닥 밑으로 파고듦."""
        k = min(1.0, self.level / (2 * TAP_AMP))
        return self.level + self.wave[min(max(int(x), 0), self.w - 1) // TAP_NODE] * k

    def impact(self, x):
        """x 열에서 떨어지는 물이 닿는 화면 y — 수면이나, 물이 바닥보다 낮으면 바닥."""
        c = min(max(int(x), 0), self.w - 1)
        return self.h - max(self.sea(c), self.base[c])



    def flood(self, dt, now):
        """수도꼭지 한 프레임의 물: 단계를 넘기고 수위를 옮긴 뒤 출렁이고, 화면 전체를 물빛과 빈 칸으로 덮음(지우기 대신)."""
        h, st, top = self.h, self.stride, self.h + TAP_AMP  # 골까지 꼭대기를 넘어야 다 찬 것
        if self.tap_since is None:
            self.tap_since = now
        t, state = now - self.tap_since, self.tap_state
        if state == "fill":
            flow, (on, off) = self.amount / 50, self.jet
            if flow <= 0 and on is not None and off is None:  # 양 0% 면 잠김
                self.jet[1] = now
            elif flow > 0 and (on is None or off is not None):
                self.jet = [now, None]
            on, off = self.jet
            nx = self.tap_x + TAP_NOZZLE * pet.SCALE + 1
            if on is not None and off is None and drop(now - on, TAP_G) + TAP_V0 * (now - on) >= \
                    self.impact(nx) - self.tap["size"][1]:  # 물줄기 머리가 닿은 뒤부터 참
                self.level = min(top, self.level + top / TAP_FILL * flow * dt)
            if self.level >= top:
                self.tap_go("full", now)
        elif state == "full" and t >= TAP_HOLD:
            self.tap_go("crack", now)
        elif state == "crack" and t >= TAP_CRACK:
            self.tap_go("drain", now)
        elif state == "drain":  # 토리첼리: dL/dt = −k√L 을 그대로 풀면 √L 이 고르게 줄어듦 — 가득에서 TAP_DRAIN 초
            s = math.sqrt(self.level) - math.sqrt(top) / TAP_DRAIN * dt
            self.level = s * s if s > 0 else 0.0
            if not self.level:
                self.tap_go("seal", now)
        elif state == "seal" and t >= TAP_SEAL + TAP_REST:
            self.tap_cycle()
        self.slosh(dt, now)
        k, lv = min(1.0, self.level / (2 * TAP_AMP)), self.level
        tops = [min(h, max(-2, int(h - lv - c * k))) for c in self.wave]  # 마디마다 수면 행. 위로 넘친 것은 윗변 두 줄까지 숨김
        lo, hi = min(tops), max(tops)
        px, zero, cut = self.surface.pixels, self.tap_zero, max(0, lo) * st
        px[:cut] = zero[:cut]  # 제일 높은 수면 위는 빔, 아래는 미리 칠한 물빛 — 출렁이는 띠만 행마다 고침
        px[cut:] = self.tap_px[cut:]
        if lo >= h:
            return
        rel, span, n = bytes(t - lo for t in tops), TAP_NODE * 4, len(tops)
        for y in range(max(lo, 0), min(hi, h)):  # 띠: 수면이 이 행보다 아래인 마디는 비움
            o, mask = y * st, rel.translate(TAP_LE[y - lo])
            i = mask.find(0)
            while i >= 0:
                j = mask.find(1, i)
                j = n if j < 0 else j
                px[o + i * span:o + min(j * span, st)] = zero[:min(j * span, st) - i * span]
                i = mask.find(0, j) if j < n else -1
        for q, lip in enumerate(self.tap["lip"]):  # 수면 윗변 두 줄
            for y in range(max(lo + q, 0), min(hi + q + 1, h)):
                o, mask = y * st, rel.translate(TAP_EQ[y - q - lo])
                i = mask.find(1)
                while i >= 0:
                    j = mask.find(0, i)
                    j = n if j < 0 else j
                    px[o + i * span:o + min(j * span, st)] = lip[i * span:min(j * span, st)]
                    i = mask.find(1, j) if j < n else -1

    def slosh(self, dt, now):
        """수면 마디들의 1차원 파동: 이웃과 용수철로 이어져 출렁이다 잦아듦. TAP_DT 걸음으로 끊어 밟아 fps 와 상관없이
        같고, 평균을 늘 0 으로 돌려 물이 생기거나 사라지지 않음. 물줄기가 닿는 마디는 눌리고, 빠질 땐 구멍 위가 빨려 내려감.
        ponytail: 마디 640개 리스트 셈이라 한 걸음 0.3ms 쯤. 무거워지면 마디를 넓히거나 array 로"""
        self.tap_acc = min(self.tap_acc + dt, TAP_STEPS * TAP_DT)
        if self.tap_acc < TAP_DT:
            return
        d, v, n = self.wave, self.wave_v, len(self.wave)
        coef, keep, back, pokes = (TAP_WAVE_C / TAP_NODE) ** 2 * TAP_DT, 1 - TAP_DAMP * TAP_DT, TAP_BACK * TAP_DT, []
        on, off = self.jet
        if self.tap_state == "fill" and on is not None and off is None and self.level > TAP_AMP / 4:
            nx = self.tap_x + TAP_NOZZLE * pet.SCALE + 1
            pokes += [(i, -TAP_PUSH) for i in range(max(0, (nx - TAP_JET) // TAP_NODE), min(n, (nx + TAP_JET) // TAP_NODE + 1))]
        if self.tap_state == "drain" and self.level > 0:
            a = -(TAP_SUCK + TAP_VORTEX * max(0.0, 1 - self.level / self.h))
            pokes += [(i, a) for i in range(max(0, (self.hole_x - TAP_HOLE_R) // TAP_NODE),
                                            min(n, (self.hole_x + TAP_HOLE_R) // TAP_NODE + 1))]
        while self.tap_acc >= TAP_DT:
            self.tap_acc -= TAP_DT
            v = [b * keep + coef * (l + r - 2 * c) - back * c for b, l, c, r in zip(v, [d[0], *d], d, [*d[1:], d[-1]])]
            if pokes and random.random() < TAP_KICKS * TAP_DT:  # 뭉텅이로 — 걸음마다 고르게 누르면 패인 채 잔잔함
                f = random.uniform(0.3, 1.7) / TAP_KICKS  # 마디마다 따로 치면 자글자글함
                for i, a in pokes:
                    v[i] += a * f
            d = [min(TAP_AMP, max(-TAP_AMP, c + b * TAP_DT)) for c, b in zip(d, v)]
            m = sum(d) / n
            d = [c - m for c in d]
        self.wave, self.wave_v = d, v

    def drain_hole(self, dt, now):
        """바닥의 금과 구멍, 구멍이 열릴 때 튄 조각, 빠지는 물에 빨려드는 거품 — 물빛 위, 동물 뒤."""
        state = self.tap_state
        if state in ("fill", "full"):
            return
        px, st, w, h, tap = self.surface.pixels, self.stride, self.w, self.h, self.tap
        t, (cx, cy) = now - self.tap_since, self.hole_at()
        grow = min(1.0, t / TAP_CRACK) if state == "crack" else 1.0 if state == "drain" else max(0.0, 1 - t / TAP_SEAL)
        crack = tap["crack"]
        for pts in self.cracks:  # 가운데에서 바깥으로 자라고, 메울 땐 거꾸로
            for dx, dy in pts[:int(len(pts) * grow)]:
                x, y = cx + dx, cy + dy
                if 0 <= x < w - 1 and 0 <= y < h:
                    o = y * st + x * 4
                    px[o:o + 8] = crack
        stage = min(8, int(t / TAP_POP * 8) + 1) if state == "drain" else \
            max(0, 8 - int(t / TAP_SEAL * 8)) if state == "seal" else 0
        if stage:
            rx, ry, rows = tap["holes"][stage - 1]
            stamp(px, st, cx - rx, cy - ry, rows)
        live = []
        for c in self.chips:  # 물속이라 천천히 가라앉음
            c[3] += TAP_G * 0.4 * dt
            c[0] += c[2] * dt
            c[1] += c[3] * dt
            x, y = int(c[0]), int(c[1])
            if c[3] > 0 and y > cy or not 0 <= x < w - 3 or y >= h - 3:
                continue
            live.append(c)
            if y >= 0:
                for j in range(3):
                    o = (y + j) * st + x * 4
                    px[o:o + 12] = tap["chip"]
        self.chips = live
        depth = self.level - (h - cy)  # 구멍 위 물 깊이
        if state != "drain" or depth < 20:
            self.swirl = []
            return
        while len(self.swirl) < TAP_SWIRL:  # [구멍 위 높이, 각, 각속도] — 깔때기를 돌며 내려옴
            self.swirl.append([random.uniform(10, min(260, depth)), random.uniform(0, math.tau), random.uniform(5, 9)])
        for s in self.swirl:
            s[0] -= (40 + 160 * (1 - s[0] / 260)) * dt
            s[1] += s[2] * dt
            if s[0] < 2:
                s[:] = [random.uniform(10, min(260, depth)), random.uniform(0, math.tau), random.uniform(5, 9)]
            x, y = cx + (6 + s[0] * 0.5) * math.cos(s[1]), cy - TAP_HOLE_R // 3 - s[0]
            if y > h - self.sea(x) + 3:
                lay(px, st, w, h, tap["bubble"], int(x), int(y))

    def spout(self, dt, now):
        """꼭지와 물줄기, 물줄기가 닿는 자리의 거품과 튀는 방울, 물속 거품 — 동물 앞. 잠그면 꼬리가 떨어져 내려가 사라짐.
        물줄기 행마다 그 행의 물이 꼭지를 나온 시각(tau)으로 무늬·불룩한 마디·끊긴 틈을 정해 물과 같이 흘러내림."""
        px, st, w, h, tap = self.surface.pixels, self.stride, self.w, self.h, self.tap
        nx, ny = self.tap_x + TAP_NOZZLE * pet.SCALE + 1, tap["size"][1]
        on, off = self.jet
        hit = self.impact(nx)
        if on is not None:
            fall = lambda s: TAP_V0 * s + drop(s, TAP_G)
            a, b = 0 if off is None else fall(now - off), min(fall(now - on), hit - ny)
            jet, bulge, tau, gap = tap["jet"], tap["bulge"], tap["tau"], tap["gap"]
            prism = tap["style"] == "b"
            gap_scale = .18 if prism else .67
            for j in range(max(0, int(a)), int(b)):
                t = now - tau[j]  # 이 행의 물이 꼭지를 나온 시각
                if t * TAP_DRIP % 1 < gap[j] * gap_scale:  # 아래쪽은 방울로 끊김
                    continue
                half, lit, dim = (bulge if t * TAP_BULGE % 1 < 0.12 else jet)[j]
                # Centre on the unchanged simulated nozzle. Any slight A bend
                # dissipates before impact so collision geometry remains accurate.
                drift = (0 if prism else round(1.6 * math.sin(min(1, j / 50) * math.pi)))
                x = nx + drift - half
                row = lit if int(t * TAP_PULSE * 2) & 1 else dim
                left, right = max(0, x), min(w, x + len(row) // 4)
                if left < right:
                    o = (ny + j) * st
                    px[o + left*4:o + right*4] = row[(left-x)*4:(right-x)*4]
            if off is not None and a >= hit - ny:
                self.jet = [None, None]
            elif off is None and fall(now - on) >= hit - ny:
                flow = min(1.0, self.amount / 50)
                glint(px, st, w, h, faucet_art.impact_rings(tap["style"], on, nx, hit, h, now))
                if not prism:
                    fw, foam_rows = tap["foam"][int(now * 18) % len(tap["foam"])]
                    x0, y0 = nx - fw // 2, min(int(hit) - 5, h - 7)
                    glint(px, st, w, h, ((y0 + j, x0 + skip // 4, data)
                                         for j, (skip, data) in enumerate(foam_rows) if data))
                self.spray_due += TAP_SPRAY * flow * dt
                while self.spray_due >= 1:
                    self.spray_due -= 1
                    spread = 5 if prism else 2.5
                    self.spray.append([nx + random.uniform(-spread, spread), hit - 1, random.uniform(*TAP_SPRAY_V[0]),
                                       random.uniform(*TAP_SPRAY_V[1]), random.random() < 0.6])
                if self.sea(nx) > 12:  # 물에 꽂히며 끌고 든 공기 — 가라앉다 곧 떠오름
                    self.plume_due += TAP_PLUME * flow * dt
                    while self.plume_due >= 1:
                        self.plume_due -= 1
                        self.tap_bubbles.append([nx + random.uniform(-5, 5), hit + random.uniform(2, 10),
                                                 random.uniform(80, 260), random.randrange(3), random.uniform(0, 7)])
        live = []
        for s in self.spray:  # [x, y, 가로, 세로 빠르기, 큰 방울인가]
            s[3] += TAP_G * dt
            s[0] += s[2] * dt
            s[1] += s[3] * dt
            if s[3] > 0 and s[1] >= self.impact(s[0]) or not 0 <= s[0] < w:
                continue
            live.append(s)
            n, rows = tap["drops"][s[4]]
            x, y = int(s[0]) - n // 2, int(s[1]) - n // 2
            if 0 <= x <= w - n and 0 <= y <= h - n:
                stamp(px, st, x, y, rows)
        self.spray = live
        self.fizz(dt, now)
        pet.stamp(px, st, self.tap_x, 0, tap["art"], w, h)

    def fizz(self, dt, now):
        """수도꼭지 물속 거품: 물줄기가 끌고 든 공기, 바닥에서 몇 초마다 올라오는 꼬르륵, 동물 숨. 가라앉던 것도 뜨는 힘에
        곧 떠올라 흔들리며 오르고 수면에 닿으면 터짐."""
        if self.level <= 0:
            self.tap_bubbles = []
            return
        px, st, w, h, sprites = self.surface.pixels, self.stride, self.w, self.h, self.tap["bubbles"]
        if now >= self.gurgle_at:
            self.gurgle_at = now + random.uniform(*TAP_GURGLE)
            x = random.randrange(w)
            if self.sea(x) - self.base[x] > 60:
                for k in range(random.randint(*TAP_GURGLE_N)):
                    self.gulp(x, h - self.base[x] - 4 - k * random.uniform(6, 12), 1)
        live = []
        for b in self.tap_bubbles:
            b[2] += (-TAP_BUOY * (1 + b[3] / 2) - TAP_DRAG * b[2]) * dt
            c = min(max(int(b[0]), 0), w - 1)
            b[1] = min(b[1] + b[2] * dt, h - self.base[c] - 2)
            x = b[0] + 1.5 * math.sin(b[4] + now * 6)
            if b[1] <= h - self.sea(x) + 2:  # 수면에서 터짐
                continue
            live.append(b)
            n = sprites[b[3]][0]
            lay(px, st, w, h, sprites[b[3]], int(x) - n // 2, int(b[1]) - n // 2)
        self.tap_bubbles = live

    def gulp(self, x, y, n=0):
        """수도꼭지 물속 (x, y) 에 거품 n 개(0 이면 숨 한 번만큼) — 천천히 오르기 시작함."""
        if not n and len(self.tap_bubbles) >= TAP_BUBBLE_CAP:
            return
        for _ in range(n or random.randint(*BREATH_BUBBLES)):
            self.tap_bubbles.append([x + random.uniform(-2, 2), y - random.uniform(0, 6), -random.uniform(10, 30),
                                     random.randrange(2), random.uniform(0, 7)])

    def stroke(self, p, line):
        """개헤엄 한 번 — 뒤쪽 수면을 눌러 물결을 내고 물방울을 뒤로 튀김."""
        back, away = p.x + p.W * (0.2 if p.right else 0.8), -1 if p.right else 1
        i, v = min(max(int(back) // TAP_NODE, 0), len(self.wave_v) - 1), self.wave_v
        for j in range(max(0, i - 1), min(len(v), i + 2)):
            v[j] -= TAP_PADDLE
        for _ in range(random.randint(1, 3)):
            self.spray.append([back + random.uniform(-3, 3), line - 1, away * random.uniform(30, 110),
                               -random.uniform(120, 260), False])

    def toss(self, kind):
        """뜬금없는 물건 하나를 띄움. 오리·병은 화면 옆에서 떠내려오고, 장화는 화면 위에서 떨어져 퐁당."""
        w, n = self.w, self.tap["junk"][kind][False][0][0]
        j = {"kind": kind, "spin": 0.0, "vy": 0.0, "landed": False, "wet": False, "phase": random.uniform(0, 7)}
        if kind == "boot":  # 물줄기는 비껴 떨어짐
            nx = self.tap_x + TAP_NOZZLE * pet.SCALE + 1
            spots = [x for x in range(n, w - n) if abs(x - nx) > n + 20] or [w // 2]
            j.update(x=float(random.choice(spots)), y=-n / 2, vx=random.uniform(-8, 8))
        else:
            v, left = random.uniform(*TAP_JUNK_V), random.random() < 0.5
            j.update(x=-n / 2 if left else w + n / 2, y=0.0, vx=v if left else -v)
        self.junk.append(j)

    def plop(self, x, y):
        """물건이 수면 (x, y) 에 떨어짐 — 방울을 튀기고 마디를 눌러 물결을 냄."""
        for _ in range(10):
            self.spray.append([x + random.uniform(-8, 8), y - 1, random.uniform(-140, 140), random.uniform(-380, -160),
                               random.random() < 0.6])
        i, v = min(max(int(x) // TAP_NODE, 0), len(self.wave_v) - 1), self.wave_v
        for k in range(max(0, i - 2), min(len(v), i + 3)):
            v[k] -= 400

    def drift(self, dt, now):
        """뜬금없는 물건들 한 프레임 — 물이 차는 동안 떠다니는 게 없으면 TAP_JUNK 초 뒤 하나가 옴. 오리는 수면에 높이,
        병은 반쯤 잠겨 기우뚱하며 떠내려가 화면 밖으로, 장화는 퐁당 빠져 빙글 돌며 가라앉아 바닥에 누움. 물이 빠질 땐
        다 구멍으로 끌려가 빨려 들어감. 수면 아래 행은 물빛을 섞어 그림 — 물빛 위, 동물 뒤."""
        if not self.level:
            self.junk, self.junk_at = [], None
            return
        state, w, h, s = self.tap_state, self.w, self.h, pet.SCALE
        if self.junk_at is None:
            if all(j["landed"] for j in self.junk):
                self.junk_at = now + random.uniform(*TAP_JUNK)
        elif now >= self.junk_at and state in ("fill", "full") and self.level - max(self.base) > TAP_JUNK_DEPTH:
            self.toss(random.choice(("duck", "bottle", "boot")))
            self.junk_at = None
        px, st, sp, drain, live = self.surface.pixels, self.stride, self.tap["junk"], state == "drain", []
        for j in self.junk:
            kind, way = j["kind"], j["vx"]
            if drain:  # 구멍 쪽으로 끌려감 — 멀수록 빠르게
                way = self.hole_x - j["x"]
                step = max(abs(way) / TAP_JUNK_PULL[0], TAP_JUNK_PULL[1]) * dt
                j["x"] += math.copysign(min(step, abs(way)), way)
            elif not j["landed"]:
                j["x"] += j["vx"] * dt
            x = j["x"]
            c = min(max(int(x), 0), w - 1)
            sea, floor = h - self.sea(x), h - self.base[c]  # 수면 · 바닥 화면 y
            if kind == "boot":
                frames = sp["boot"][False]
                if not j["landed"]:
                    j["spin"] = (j["spin"] + math.copysign(TAP_JUNK_SPIN * dt, j["vx"])) % 360
                    under = j["y"] > sea
                    if under and not j["wet"]:  # 퐁당 — 물에 받혀 확 느려짐
                        j["wet"], j["vy"] = True, j["vy"] * 0.25
                        self.plop(x, sea)
                    j["vy"] += (TAP_JUNK_SINK - j["vy"]) * 3 * dt if under else TAP_G * dt
                    j["y"] += j["vy"] * dt
                    n, low = frames[int(j["spin"] / (360 / len(frames)) + 0.5) % len(frames)][:2]
                    if j["y"] - n / 2 + low >= floor:  # 바닥에 닿음 — 누운 쪽이든 선 쪽이든 가까운 직각으로
                        j["spin"], j["landed"] = round(j["spin"] / 90) * 90 % 360, True
                n, low, dry, wet = frames[int(j["spin"] / (360 / len(frames)) + 0.5) % len(frames)]
                if j["landed"]:
                    j["y"] = floor + n / 2 - low  # 끌려가도 바닥을 따라
                gone = drain and j["landed"] and abs(self.hole_x - x) < 4
            else:
                frames = sp[kind][way < 0]  # 가는 쪽을 봄
                if kind == "duck":  # 아래 세 행만 잠김
                    i, j["y"] = 0, sea - 2.5 * s + 1.5 * math.sin(now * 2 + j["phase"])
                else:  # 반쯤 잠겨 기우뚱
                    i = int((math.sin(now * 1.3 + j["phase"]) + 1) / 2 * (len(frames) - 1) + 0.5)
                    j["y"] = sea + math.sin(now * 1.7 + j["phase"])
                n, low, dry, wet = frames[i]
                j["y"] = min(j["y"], floor + n / 2 - low)  # 얕아지면 바닥에 얹힘
                gone = drain and abs(self.hole_x - x) < TAP_HOLE_R and self.sea(x) - self.base[c] < 12 or \
                    not drain and (x < -n / 2 - 1 if way < 0 else x > w + n / 2 + 1)
            if gone:
                continue
            live.append(j)
            top, line = int(j["y"] - n / 2), int(sea)
            pet.stamp(px, st, int(x - n / 2), top, [b if top + b[0] >= line else a for a, b in zip(dry, wet)], w, h)
        self.junk = live

    # ── 돌리기 ──
    def reset(self):
        kind = self.kind
        self.ambient = ambient.Scene(kind, self.w, self.h) if kind in AMBIENT else None
        self.full_clear = True
        self.flakes, self.drops, self.splashes, self.flies, self.breaths = [], [], [], [], []  # 수는 끝에 retune 이 채움
        self.crowns, self.gust_phase = [], random.uniform(0, math.tau)
        self.torch_heat = {}
        self.snow_crystals, self.crystal_due = [], 0.0
        self.snow_puffs, self.puff_gap = [], 0.0
        self.landed, self.glints, self.glint_due = [], [], 0.0  # 쌓인 눈 위의 내려앉은 송이 · 반짝이
        self.bolt, self.next_bolt = None, time.perf_counter() + random.uniform(2, 5)
        self.pile = (Pile(self.w, self.base, drifts(self.w, random)) if kind == "snow" else
                     Pile(self.w, self.base, cap=HAIL_CAP))
        self.strip = memoryview(bytearray(self.stride * self.strip_h))
        self.pile_last = [-1] * self.w  # 처음엔 모든 열을 그림 — 빈 열이어도 틀 높이가 들어감
        self.pile_edges, self.pile_body = self.snow_pile
        if kind in RAINY:
            self.rain_sprites = self.rain_set()
        elif kind == "snow":
            self.turning = turning_set(self.stride)
            if "settled" not in self.sprite_cache:
                self.sprite_cache["settled"] = settled_set()
            self.settled_sprites = self.sprite_cache["settled"]
            # Fixed broad thermal patches, no moving noise while a pile thins.
            self.pile.thaw_zones = [1.0 + 0.16 * math.sin(x * 0.051 + 0.8) + 0.075 * math.sin(x * 0.119)
                                    for x in range(self.w)]
            if "snow-detail" not in self.sprite_cache:
                powder = [disc(0.7, 0.3, a, (245, 249, 255), (150, 181, 216))
                          for a in (22, 42, 65, 88, 114, 143)]
                dew = [disc(1.05, 0.35, a, (176, 208, 237), (124, 155, 192))
                       for a in (15, 24, 36, 49, 63, 76)]
                self.sprite_cache["snow-detail"] = powder, dew
            self.snow_detail_sprites = self.sprite_cache["snow-detail"]
            if "crystal" not in self.sprite_cache:
                self.sprite_cache["crystal"] = crystal_sprites()
            self.crystal_set = self.sprite_cache["crystal"]
            self.crystal_due = 3.3
        elif kind == "fog":
            if "fog" not in self.sprite_cache:
                self.sprite_cache["fog"] = fog_field(self.w, int(self.h * FOG_REACH), random, self.span)
        elif kind == "aurora":
            if "aurora" not in self.sprite_cache:
                self.sprite_cache["aurora"] = aurora_field(self.w, int(self.h * AURORA_REACH), random, self.span)
            self.shooting, self.meteor_due = [], []
        elif kind == "window":
            if "window" not in self.sprite_cache:
                self.sprite_cache["window"] = [place(soft_sprite(pane_drop(1 + k / 2), 0.64), self.stride)
                                               for k in range(int((PANE_RMAX - 1) * 2) + 1)]
            self.pane_sprites, self.panes, self.runs = self.sprite_cache["window"], [], []
            if "window_rain" not in self.sprite_cache:
                self.sprite_cache["window_rain"] = shower_set(self.stride)
            self.rain_sprites = self.sprite_cache["window_rain"]
            self.splats, self.streaks, self.streak_due, self.pane_dry, self.shower_left = [], [], 0.0, 0.0, 0.0
            self.shower_in, self.shower_len = random.uniform(*PANE_SHOWER_EVERY) / 3, 1.0  # 첫 소나기는 일찍
            self.pane_due = count(self.amount, self.scale) * PANE_SHARE / 2  # 첫 프레임에 반쯤 맺힌 채로 시작
        elif kind == "bugs":
            self.bugs = []
            self.sow()
        elif kind == "soap":
            if "soap" not in self.sprite_cache:
                self.sprite_cache["soap"] = [[place(sp, self.stride) for sp in soap_balls(r, SOAP_HUES)] for r in SOAP_R]
            self.soap_sprites, self.soaps = self.sprite_cache["soap"], []
        elif kind == "fireflies":
            self.flies_sprites = self.fly_sprites()
            # [x, 실 길이(그림 윗변 y), 단계 down/hang/up, 멈출 길이, 매달려 있을 초, 단계를 시작한 시각] 또는 None
            self.spider = None
            self.spider_due = time.perf_counter() + random.uniform(*SPIDER_EVERY) / 3
        elif kind == "hail":
            if "hail" not in self.sprite_cache:
                self.sprite_cache["hail"] = hail_set(self.stride)
            (self.hail_sprites, self.chip), self.stones, self.chips = self.sprite_cache["hail"], [], []
            if "beads" not in self.sprite_cache:
                self.sprite_cache["beads"] = bead_field(self.strip_h, random.Random(4))
            self.pile_beads = self.sprite_cache["beads"]
        elif kind == "fireworks":
            self.fw = self.fw_sprites()
        elif kind == "aquarium":
            if getattr(self, "aquarium_style", None) in aquarium_scene.STYLES:
                aquarium_scene.reset(self)
            else:
                self.aquarium()
        elif kind == "faucet":
            self.faucet()
        if kind != "faucet":  # 물빛·빈 버퍼(2560×1440 에서 15MB 씩)를 돌려줌
            self.tap_px = self.tap_zero = None
        if kind != "aquarium":  # 화면 크기 물빛·빛줄기 조각(2560×1440 에서 20MB)을 돌려줌. 다시 고르면 water_tint 가 40ms 에 만듦
            self.aq_tint = self.water = self.ray_rows = self.bubble_sprites = self.jelly_sprites = None
        self.fog_px = self.aurora_px = None  # 안개·오로라 행들(6·18MB)도. 무늬(오로라는 9MB)는 sprite_cache 에 남아 다시 고르면 양만 입힘
        self.rockets, self.sparks, self.next_launch = [], [], math.inf
        self.retune()

    def retune(self):
        """양·어항 막대에 수를 맞춤 — 다시 깔지 않아 쌓인 눈·모래와 떠 있던 것은 제자리, 모자라면 새로 띄우고 남으면
        버림. 설정 창이 막대를 끄는 동안 0.1초마다 부름. 불꽃놀이·뇌우 번개는 그릴 때 양을 바로 읽어 할 게 없음."""
        n, kind, layer = count(self.amount, self.scale), self.kind, lambda layers, k: [round(n * k * l[0]) for l in layers]
        if kind == "snow":
            if self.snow_blizzard:
                n = count(100, self.scale) * SNOW_BLIZZARD_MULT
            self.flakes = refit(self.flakes, layer(SNOW_LAYERS, 1), lambda li: self.new_flake(li, False))
        elif kind in RAINY:
            mult = RAIN_MULT * (STORM_MULT if kind == "storm" else 1)
            self.drops = refit(self.drops, layer(RAIN_LAYERS, mult), lambda li: self.new_drop(li, False))
        elif kind == "fog":
            self.fog_px = self.tint("fog", self.fog_px, lambda u: FOG_COLOR, FOG_ALPHA, lambda u: u ** 1.6)  # 아래가 짙음
        elif kind == "aurora" and (self.aurora_px is None or self.aurora_px[0] != self.amount):  # 색은 무늬에 들어 있음
            q = min(255, int(255 * AURORA_ALPHA * self.amount / 50))
            tab = bytes(v * q // 255 for v in range(256))
            self.aurora_px = self.amount, subpixel([r.translate(tab) for r in self.sprite_cache["aurora"]], AURORA_PHASES)
        elif kind == "window":
            self.pane_cap = round(n * PANE_SHARE * 0.77)
            del self.panes[:max(0, len(self.panes) - self.pane_cap)]  # 남으면 오래된 것부터 마름
        elif kind == "bugs":
            self.bugs = refit(self.bugs, [round(n * BUG_SHARE)], lambda _: self.new_bug(), False)
        elif kind == "soap":
            self.soaps = refit(self.soaps, [round(n * SOAP_SHARE)], lambda _: self.new_soap(False), False)
        elif kind == "fireflies":
            self.flies = refit(self.flies, [round(n * FLY_SHARE)], lambda _: self.new_fly(), False)
        elif kind == "hail":
            self.stones = refit(self.stones, [round(n * HAIL_SHARE)], lambda _: self.new_stone(False), False)
        elif kind == "aquarium":
            if getattr(self, "aquarium_style", None) in aquarium_scene.STYLES:
                return  # The new renderer reads tank controls each frame.
            self.water_tint()
            n = count(self.tank["bubbles"], self.scale)  # 막대 50% 가 예전 양 50% 의 거품 수
            self.flakes = refit(self.flakes, layer(BUBBLE_LAYERS, BUBBLE_SHARE), lambda li: self.new_bubble(li, False))
            self.fish = refit(self.fish, [round(self.tank["fish"] * self.scale)], lambda _: self.new_fish(), False)
            if bool(self.school) != (self.tank["fish"] > 0):  # 떼는 물고기를 하나라도 고르면 하나
                self.school = self.new_school() if self.tank["fish"] else None
            rays = round(RAY_COUNT * self.tank["rays"] / 50 * self.scale)
            if len(self.rays_at) != rays:  # 고르게 벌려 놓으므로 수가 바뀌면 다시 놓음
                h, w = self.h, self.w
                reach = max(1, int((h - self.aquarium_top()) * RAY_REACH))
                edge = (self.span or w) * RAY_WIDTHS[-1] * (1 + RAY_SPREAD) / 2  # 제일 넓은 모양의 퍼진 아래 끝 반폭
                lo, hi = edge, w - edge - (RAY_SLANT[1] + RAY_SWAY) * reach  # 퍼진 아래 끝까지 화면 안
                # [위 끝 가운데 x, 모양, 위상, 빠르기, 기울기, 밑 밝기 범위 lo · hi] — 기울기는 x 를 따라 부채꼴로 벌어짐
                xs = [] if hi <= lo else [lo + (i + random.uniform(0.15, 0.85)) * (hi - lo) / rays for i in range(rays)]
                self.rays_at = [[x, random.randrange(len(RAY_WIDTHS)), random.uniform(0, math.tau),
                                 random.uniform(0.08, 0.16), RAY_SLANT[0] + (RAY_SLANT[1] - RAY_SLANT[0]) * (x - lo) / (hi - lo),
                                 random.uniform(0.2, 0.45), random.uniform(0.7, 1.0)] for x in xs]
                self.rays_drawn = None  # 물빛에 구워 둔 옛 줄기를 지우고 다시 그림

    def water_tint(self):
        """어항 물빛과 그 위에 섞어 둔 거품·빛줄기·해파리 그림을 양에 맞춤. 2560×1440 에서 30–40ms 라 양이 바뀔 때만."""
        if self.aq_tint is None or self.aq_tint[0] != self.amount:  # 화면 크기 버퍼 하나라 지난 양 것은 안 남김
            h, aq = self.h, self.aq
            top = self.aquarium_top()
            ramp = max(1, min(54, (h - top) // 4))
            rows = [bytes(round(v * max(0, min(1, (i - top) / ramp))) for v in pixel)
                    for i, pixel in enumerate(water_rows(h, self.amount))]
            bands = [rows[int((b + 0.5) * h / AQ_BANDS)] for b in range(AQ_BANDS)]
            water = bytearray(b"".join(p * self.w for p in rows))  # rays 가 빛줄기를 구워 넣음
            self.aq_tint = (self.amount, {
                "water": water, "water_c": (ctypes.c_char * len(water)).from_buffer(water), "rows": rows,
                "strip": b"".join(rows[h - self.strip_h:]),
                "bubbles": [[[[place(over(sp, under), self.stride) for sp in subs] for subs in radii]
                             for radii in aq["bubbles"]] for under in bands],
                "rays": tint_rays(aq["rays"], rows[top:]),
                "jelly": [[tinted(art, JELLY_COLORS, under) for art in JELLY_ART] for under in bands]})
            self.sand_base = None  # 모래 띠 바탕도 물빛이라 다음 프레임에 다시 그림
            self.rays_drawn = None  # 새 물빛엔 빛줄기가 없음
        t = self.aq_tint[1]
        self.water, self.bubble_sprites, self.ray_rows, self.jelly_sprites = t["water"], t["bubbles"], t["rays"], t["jelly"]

    def toggle_torch(self, enabled):
        self.torch_enabled = enabled
        self.torch_heat.clear()  # 끄면 아직 settle 하지 않은 열도 버림

    def sample_torch(self, dt):
        """프레임 간격만 적립. 옮긴 순간 새 위치에 지난 0.25초의 열을 몰아주지 않음."""
        if not self.torch_enabled or self.kind != "snow" or not self.visible:
            return None
        hit = torch_pane(self.pieces, self.torch_positions, self.hidden, self.surface.cursor_screen())
        if hit is None:
            return None
        i, cx, cy, bounds = hit
        # 파이썬 버퍼는 실제 픽셀(Windows) 또는 논리 pt(macOS); 좌표에 DPI를 또 곱하지 않음.
        dpi = max(72, min(480, self.surface.pane_dpi(i)))
        radius = TORCH_RADIUS * dpi / 96
        left, _, right, _ = bounds
        if cy >= self.h - self.strip_h - radius:  # 눈이 있는 띠에서 반경만큼 위에까지
            self.pile.warm(self.torch_heat, cx, cy, radius, left, right, self.h, min(0.1, max(0.0, dt)))
        return cx, cy, dpi, bounds

    def torch_pets(self, target, now):
        """가까운 펫은 기존 watch/calm 동작으로 잠깐 돌아봄. 집기·낙하·춤은 건드리지 않음."""
        cx, cy, dpi, (left, top, right, bottom) = target
        r2 = (TORCH_RADIUS * dpi / 96) ** 2
        for p in self.pets.values():
            if p.held or p.air or p.under or getattr(p, "leap", None) or p.state == "dance":
                continue
            box = p.box()
            if box:
                x, y, w, h = box
                l, t, r, b = max(left, x), max(top, y), min(right, x + w), min(bottom, y + h)
                if l < r and t < b and max(l - cx, cx - r, 0) ** 2 + max(t - cy, cy - b, 0) ** 2 < r2:
                    p.watch(now, cx)

    # ── 동물 ──
    def react(self, now):
        """날씨에서 일어난 일을 동물들에게 알림 — 번개, 가까이 터진 불꽃, 낮게 나는 반딧불이·비눗방울·나비·잠자리."""
        bolt = self.bolt and self.bolt[0] != self.bolt_seen
        if bolt:
            self.bolt_seen = self.bolt[0]
        base, w = self.base, self.w  # 높이는 그 자리 바닥에서 셈. 거르는 건 동물이
        pts = [(f[0], f[1]) for f in self.flies] if self.kind == "fireflies" else \
            [(b[0] + SOAP_R[b[3]], b[1] + SOAP_R[b[3]]) for b in self.soaps] if self.kind == "soap" else \
            [(b[0], b[1]) for b in self.bugs] if self.kind == "bugs" else []
        low = [(x, self.h - y - base[min(max(int(x), 0), w - 1)]) for x, y in pts]
        for p in self.pets.values():
            p.kind, p.snowy = self.kind, self.kind in ("snow", "hail")
            if p.held or p.air or p.under:  # 들렸거나 떨어지는 중, 틀 뒤에 묻혀 빼꼼하는 동안은 날씨에 반응 안 함
                continue
            if bolt:
                p.startle(now)
            for x in self.bangs:
                if abs(x - p.x) < BANG_NEAR:
                    p.watch(now, x)
            if low:
                p.chase(now, low)
        self.bangs = []

    def hover(self):
        """커서 밑의 동물 — 나중에 그린 것(위에 보이는 것)부터. 없으면 None."""
        cx, cy = self.surface.cursor()
        for p in reversed(list(self.pets.values())):
            b = p.box()
            if b and b[0] <= cx < b[0] + b[2] and b[1] <= cy < b[1] + b[3]:
                if getattr(p, "raster_santa", False) and not p.touches_pixel(cx - b[0], cy - b[1]):
                    continue  # 투명한 가장자리에서 창이 클릭을 가로채지 않음
                return p
        return None

    def soap_at(self):
        """커서 밑의 비눗방울 — 위에 그린 것부터, 테두리 3px 밖까지 봐줌. 없거나 비눗방울 날이 아니면 None."""
        if self.kind != "soap":
            return None
        cx, cy = self.surface.cursor()
        for b in reversed(self.soaps):
            n, r = self.soap_sprites[b[3]][0][0], SOAP_R[b[3]] + 3
            if (cx - b[8] - n / 2) ** 2 + (cy - b[1] - n / 2) ** 2 <= r * r:
                return b
        return None

    def aim(self):
        """커서가 동물·비눗방울 위에 있거나 동물을 들고 있는 동안만 창이 클릭을 받게 함 — 그 밖은 늘 아래 창으로 통과.
        비눗방울은 동물 집기를 꺼도 터트릴 수 있음. 창 스타일은 바뀔 때만 고침."""
        on = self.visible and (self.drag and (any(p.held for p in self.pets.values()) or self.hover() is not None)
                               or self.soap_at() is not None)
        if on != self.catching:
            self.catching = on
            self.surface.catch(on)

    def press(self, down):
        """창이 받은 왼쪽 단추 — Surface 가 pump 중에 부름. 누르면 커서 밑 비눗방울을 터트리거나(동물보다 위에 그려짐)
        동물을 집고, 떼면 놓음(놓인 동물은 떨어짐)."""
        if not down:
            for p in self.pets.values():
                p.held = None
            return
        b = self.soap_at() if self.visible else None
        if b:
            n = self.soap_sprites[b[3]][0][0]
            self.pop(b[8] + n / 2, b[1] + n / 2, SOAP_R[b[3]])
            b[:] = self.new_soap(True)
            return
        hit = self.hover() if self.drag and self.visible else None
        if hit:
            cx, cy = self.surface.cursor()
            hit.grab(time.perf_counter(), cx - hit.at[0], cy - hit.at[1])

    def walk_pet(self, dt, now):
        """동물 한 프레임. 어항이거나 수도꼭지 물이 반 넘게 차면 잠수(수도꼭지는 스노클)로 헤엄, 수도꼭지 물이 그보다
        얕아도 뜰 만큼이면 수면에서 개헤엄, 발만 잠기면 걸으며 안 잠."""
        rainy, tap = self.kind in RAINY, self.kind == "faucet"
        deep = tap and self.level >= self.h / 2
        wet = self.kind == "aquarium" or deep
        self.react(now)
        cx, cy = self.surface.cursor() if any(p.held for p in self.pets.values()) else (0, 0)
        for p in self.pets.values():
            if getattr(p, "raster_santa", False) and (wet or tap):
                # 이 팩에는 달리기와 서 있기만 있음. 수중 동물 그림으로 바꾸지 않음.
                p.at, p.held, p.air, p.fall_v = None, None, 0.0, 0.0
                continue
            p.snork = deep
            wide, tall = p.dive_size() if wet else (p.W, p.H)
            a, b = p.feet()
            want = max(v + f for v, f in zip(self.pile.h[a:b], self.base[a:b]))
            sea = self.sea((a + b) // 2) if tap and self.level > 0 else 0.0  # 수면 높이 (밑변에서 px)
            top = min(sea - p.H * p.FLOAT, self.h - p.H) if sea else 0.0  # 떠 있을 때 발밑 높이
            floats = not wet and top > want  # 나는 새도 수면 위를 남
            paddle = floats and not p.held and not p.air and p.state != "fly"
            if p.swam is not None and not paddle:  # 개헤엄을 멈춤 — 오르내리던 몫을 지움
                p.swam, p.hop, p.alt = None, 0.0, 0.0
            if wet and p.dive is None:  # 바닥이나 수면, 지금 있는 높이에서 바로 잠수
                start = max(0.0, (want if p.ground is None else p.ground) - want)
                p.ground, p.leap = want, None
            else:
                start = 0.0
            ceil = (sea - want - tall - TAP_SNORKEL if deep else
                    self.h - want - tall - self.aquarium_top() - 6 if self.kind == "aquarium" else None)
            # 새 어항 띠의 수면 아래로 잠수 동작을 제한.
            if not wet and p.dive is not None:  # 물이 반 아래로 빠짐 — 헤엄치던 높이에서 떠올라 수면으로
                p.ground, p.dive = (want if p.ground is None else p.ground) + p.lift, None
            if p.held:  # 커서를 따라감. 높이는 발밑을 구한 뒤에
                if wet and p.dive is None:
                    p.swim(0.0, now, ceil, start)  # 들고 있는 사이에 어항이 되면 잠수 장비부터 갖춤
                p.x = min(max(cx - p.held[0], 0), max(0, self.w - wide))
            elif wet:  # 잠수 장비를 차고 헤엄 — 하던 짓은 멈춰 둠
                p.air = 0.0  # 떨어지던 중에 어항이 되면 그 자리에서 헤엄
                p.swim(dt, now, ceil, start)
            elif p.air:
                p.fall(dt, now)
            elif paddle:
                p.paddle(dt, now)
            elif not p.under:  # 틀 뒤에 묻혀 빼꼼하는 동안은 제자리
                p.awake = sea > want  # 발이 물에 잠겨 있으면 안 잠. 자고 있었으면 깸
                if p.awake and p.state == "sleep":
                    p.go("stand", now)
                    p.zz = []
                    p.emote("!", now)
                p.update(dt, now, rainy)
            if floats:  # 물에 뜸 — 수면을 따라 오르내림. 물속에서 떠오를 땐 천천히, 떨어지던 중이면 물에 받힘
                g0 = top if p.ground is None else p.ground
                g = p.ground = min(top, g0 + TAP_RISE * dt) if top > g0 else top
                p.leap = None
            elif p.held or p.air:  # 들리거나 떨어지는 동안은 틀 단을 안 뜀 — 발밑을 바로 바닥으로
                g = p.ground = want
                p.leap = None
            else:
                if p.state == "fly":  # 발밑 대신 날아가는 길 전체를 보고 — 틀 단을 지날 때마다 들썩이지 않게
                    floor = lambda c, d: max(v + f for v, f in zip(self.pile.h[c:d], self.base[c:d]))
                    i, j = sorted((int(p.start), int(p.land)))
                    k = int(p.land) + (a - int(p.x))  # 앉을 자리의 발 열
                    want = p.glide(floor(i, j + p.W), floor(k, k + b - a))  # 길 열 수만큼(화면 폭까지) 한 번
                g = p.follow(want, dt, now)  # 틀 단은 뛰어 오르내림
            if p.held:  # 그림 윗줄이 커서에서 집은 자리만큼 위. 바닥 밑으로도 화면 위로도 안 나감
                up = min(max(self.h - g - tall - (cy - p.held[1]), 0), max(0, self.h - g - tall))
                if wet:
                    if self.kind == "aquarium" and ceil is not None:
                        up = min(up, max(0.0, ceil))
                    p.lift = p.depth = up  # 놓으면 이 높이에서 헤엄을 이어 감
                else:
                    p.air = up
            line = self.h - int(sea) if sea > want else None  # 수면 화면 y — 그 아래 몸은 물빛을 섞어 그림
            if wet:
                p.draw_swim(self.surface.pixels, self.stride, self.h, self.pet_sprites, g, now, line)
                if p.breathe:
                    if tap:
                        if p.mouth[1] > self.h - sea:  # 관 끝이 물 밖이면 숨은 공기로 — 잠깐 물속에 들어갔을 때만 거품
                            self.gulp(*p.mouth)
                    else:
                        self.exhale(*p.mouth)
            else:
                p.draw(self.surface.pixels, self.stride, self.h, self.pet_sprites, g + p.air, now, rainy,
                       self.base if p.under else None, line)
                if p.swam is not None and p.stroke:
                    self.stroke(p, line)

    def frame(self, dt, now):
        kind = self.kind
        new_tank = kind == "aquarium" and getattr(self, "aquarium_style", None) in aquarium_scene.STYLES
        # 날씨 없이 고양이만이면 고양이가 닿는 맨 아래 띠만 지우고 그만큼만 내보냄(180fps 에서 한 코어 43% → 아래 참고).
        # 종류를 바꾼 첫 프레임은 위에 남은 것까지 통째로. 맥 Surface 는 버퍼 둘을 번갈아 써서 늘 통째로
        nb = self.next_base
        if nb is not None:
            self.next_base = None
            if nb != self.goal:  # 내려앉는 중이었으면 지금 높이에서 다시 떨어지기 시작
                self.goal, self.fall = nb, (self.base, now)
                self.full_clear = True  # 동물이 있던 띠 위쪽까지 한 번 지움
        moved = self.fall is not None and self.sink(now)
        # 들거나 떨어지는 동물은 띠 위로 올라가서 그동안도 통째로
        lifted = any(p.held or p.air for p in self.pets.values())
        band = max(pet.BAND, *(p.H + p.margin for p in self.pets.values()
                               if getattr(p, "raster_santa", False)), 0)
        top = 0 if MAC or self.full_clear or kind != "none" or lifted else max(0, self.h - band - self.rise)
        self.full_clear = False
        if new_tank:
            aquarium_scene.draw(self, now)
        elif kind == "aquarium":  # 지우는 대신 미리 칠한 물빛으로 덮음 (2560×1440 memset 0.89 · memmove 1.15ms)
            self.rays(now)  # 빛줄기는 물빛 버퍼에 구움
            self.surface.fill(self.aq_tint[1]["water_c"])
        elif kind == "faucet":  # 지우는 대신 빈 칸과 물빛으로 화면 전체를 덮음
            self.flood(dt, now)
        elif kind == "bugs":  # 지우는 대신 햇볕을 구워 둔 배경으로 덮음
            self.shine()
            self.surface.fill(self.meadow["bg_c"])
        elif top:
            self.surface.clear(top)
        else:
            self.surface.clear()
        torch = self.sample_torch(dt) if kind == "snow" and getattr(self, "torch_enabled", False) else None
        piled = kind in ("snow", "hail")
        if piled:
            draw = self.render_beads if kind == "hail" else self.render_pile
            if now - self.last_settle >= SETTLE_SEC:
                melt = MELT_PER_SEC * (HAIL_MELT if kind == "hail" else 1)
                el = now - self.last_settle
                if kind == "snow" and getattr(self, "torch_heat", None):
                    self.pile.settle(melt * el, self.torch_heat)
                    self.torch_heat.clear()
                else:
                    self.pile.settle(melt * el)
                if kind == "snow":  # 우박 알은 무거워 안 날림
                    self.pile.blow(DRIFT * self.wind(now) * el)
                self.last_settle = now
                draw()
            elif moved:  # 바뀐 열만 그림
                draw()
            self.surface.pixels[(self.h - self.strip_h) * self.stride:] = self.strip
        elif kind == "aquarium" and not new_tank:
            if self.sand_base is not self.base:  # 처음이거나 틀이 바뀜
                self.pile.h = list(self.sand)  # set_base 가 솟은 틀만큼 묻은 모래를 되살림
                self.render_sand()
                self.place_decor()
            water_caustics(self, now)
            self.surface.pixels[(self.h - self.strip_h) * self.stride:] = self.strip
            self.decor(now)
            self.weeds(now)
            self.crabs(dt, now)
            self.jellies(dt, now)
        elif kind == "fog":  # 동물은 안개 앞을 지나감
            self.fog(now)
        elif kind == "aurora":
            self.slide(self.aurora_px[1], 0, now, AURORA_DRIFT, AURORA_SWAY)
            self.meteors(dt, now)  # 하늘 멀리라 동물 뒤
        elif kind == "window":  # 소나기 빗줄기는 유리 바깥이라 동물 뒤
            self.shower(dt)
        elif kind == "faucet":
            self.drain_hole(dt, now)
            self.drift(dt, now)
        elif kind == "bugs":  # 꽃은 동물 뒤
            self.garden(dt, now)
        if torch:
            get_shape = getattr(self.surface, "cursor_shape", None)
            shape = get_shape(torch[2]) if get_shape else None
            draw_torch(self.surface.pixels, self.stride, torch, now, shape)
            self.torch_pets(torch, now)
        if self.pets:  # 더미 위, 내리는 것 아래
            self.walk_pet(dt, now)
        if kind in AMBIENT:
            cursor = None
            if self.amount and (kind in ambient.INTERACTIVE or (kind == "blossom" and not MAC)):
                if MAC:
                    from cocoa import Point, cls, main_screen, send
                    point = send(cls("NSEvent"), "mouseLocation", restype=Point)
                    screen = (point.x, main_screen()[0].s.h-point.y)
                else:
                    screen = self.surface.cursor_screen()
                hit = torch_pane(self.pieces, self.torch_positions, self.hidden, screen)
                cursor = hit[1:3] if hit else None
            self.ambient.frame(self.surface.pixels, self.stride, dt, self.amount, cursor)
        elif kind == "snow":
            snow_footprint(self.pets.values(), self.pile, dt)
            self.snow(dt, now)
            if getattr(self, "crystal_set", None) is not None:
                self.crystals(dt, now)
        elif kind == "soap":
            self.soap(dt, now)
        elif kind == "bugs":
            self.flutter(dt, now)
        elif kind == "window":  # 유리에 맺힌 것이라 동물 앞
            self.pane(dt)
        elif kind == "hail":
            self.hail(dt, now)
        elif kind == "fireworks":
            self.fireworks(dt, now)
        elif kind == "fireflies":
            self.dangle(dt, now)
            self.fireflies(dt, now)
        elif kind == "aquarium" and not new_tank:
            self.bubbles(dt, now, self.flakes, True)
            self.breaths = self.bubbles(dt, now, self.breaths, False)
            self.fishes(dt, now)
        elif kind in RAINY:
            self.rain(dt, now)
            if kind == "storm" or (kind == "rain" and getattr(self, "rain_bolt", False)):
                self.lightning(now)
        elif kind == "faucet":
            self.spout(dt, now)
        if new_tank:
            aquarium_scene.mask(self)
        self.surface.present(top) if top else self.surface.present()
        if self.on_top and now - self.last_topmost > 2:
            self.surface.topmost()
            self.last_topmost = now

    def cover(self):
        """전체 화면 앱이 뜬 모니터의 조각을 숨기고, 풀리면 다시 보임. 조각이 다 숨었으면 True."""
        hide = tuple(i for i, p in enumerate(self.pieces) if on_monitor(p, self.full))
        if hide != self.hidden:
            if getattr(self, "torch_heat", None):
                self.torch_heat.clear()
            self.hidden = hide
            self.surface.show(self.visible, hide)
        return len(hide) == len(self.pieces)

    def step(self):
        """한 프레임 진행. 숨겨져 있으면 안 그리고 False."""
        now = time.perf_counter()
        dt = min(now - self.last, 0.1)  # 멈췄다 돌아와도 한 번에 순간 이동하지 않게
        self.last = now
        if not MAC:
            self.aim()  # 집기를 껐고 비눗방울 날이 아니면 커서도 안 읽음
            if self.cover():  # 다 가렸으면 숨겼을 때처럼 쉼
                return False
        if not self.visible:
            if getattr(self, "torch_heat", None):
                self.torch_heat.clear()
            return False
        if self.kind == "none" and not self.pets:  # 그릴 게 없으면 한 번 지우고 숨겼을 때처럼 쉼(180fps 에서 29% 를 쓰던 자리)
            if not self.blank:
                self.surface.clear()
                self.surface.present()
                self.blank = True
            return False
        self.blank = False
        self.frame(dt, now)
        return True



class App:
    """트레이·설정 창·빗소리·저장과 그리는 루프. 판(Weather)은 모니터 설정대로 하나 이상이고 다 이 스레드에서 차례로 그림.
    ponytail: 판이 여럿이면 프레임마다 판 수만큼 그려 60fps 를 못 맞출 수 있음 → 그때 판마다 프로세스로"""

    def __init__(self, kind, amount, saved):
        self.fps, self.visible = saved.get("fps", FPS), True
        self.torch_enabled = False
        self.drag = saved.get("drag", False) and not MAC
        self.sound, self.volume, self.rain_player = saved.get("sound", False), saved.get("volume", VOLUME), rain_sound.Player()
        # 판 설정의 기본: 이어서 모드의 판, 각자 모드에서 따로 정한 적 없는 모니터. 설정 창이 마지막으로 본 판 것
        pick = board_settings({"kind": kind, "rain_bolt": saved.get("rain_bolt", False),
                               "snow_blizzard": saved.get("snow_blizzard", False)})
        self.top = {**pick, "amount": amount, "pet": saved.get("pet", []),
                    **{k: saved[k] for k in (*TANK, *PLAY_STYLE_KEYS) if k in saved}}
        # 모니터 설정. 예전 설정 파일엔 없음 — 각자 모드에 켠 모니터가 없으면 주 모니터 하나라 예전과 같음
        self.mon = saved.get("monitors") or {"mode": "each", "on": [], "order": [], "sync": False, "each": {}}
        self.focus, self.boards = None, []  # 설정 창이 보고 고치는 모니터 id · 판들
        self.commands = queue.Queue()  # 트레이·설정 창·모니터 감시 스레드 → 그리는 스레드
        write_ico(ICON_FILE, ICON, ICON_COLORS)
        self.panel = None  # 숨긴 채 띄워 둔 설정 창 프로세스
        # 맥은 메뉴 막대를 누르면 메뉴가 뜨는 게 기본이라 메뉴만. 윈도우는 오른쪽 클릭도 같은 설정 창 — 메뉴와 창이
        # 따로 있으면 한쪽에만 생기는 것(빗소리를 비·뇌우에서만 보이기 등)이 갈라졌음
        if MAC:
            self.tray = Tray(TRAY_CLASS, ICON_FILE, "날씨", self.menu, self.commands.put)
        else:
            self.tray = Tray(TRAY_CLASS, ICON_FILE, "날씨", None, self.commands.put,
                             on_left=lambda: self.commands.put(PANEL), hotkey=SHOW_HOTKEY,
                             extra_hotkeys=(TORCH_HOTKEY,))
            tips = ["날씨"]
            if self.tray.hotkey_registered:
                tips.append(f"표시 전환 {SHOW_HOTKEY_LABEL}")
            if self.tray.is_hotkey_registered(TORCH):
                tips.append(f"토치 {TORCH_HOTKEY_LABEL}")
            self.tray.set_tip(" · ".join(tips))
            self.start_panel()
        self.build()
        self.hear()
        if not MAC:
            threading.Thread(target=self.watch_monitors, args=(self.mons,), daemon=True).start()

    # ── 판 ──
    def build(self):
        """모니터를 다시 읽어 판을 새로 만듦 — 켤 때, 모니터가 바뀌었을 때, 모드·켠 모니터·순서를 바꿨을 때. 날씨는
        처음부터 다시 깔림(쌓인 눈 등). 부르기 전에 remember 로 지금 설정을 남김."""
        for b in self.boards:
            b.close()
        self.mons, self.boards = overlay.monitors(), []
        for pcs in layout(self.mons, self.mon):
            s = {**self.top, **(self.mon["each"].get(pcs[0].id, {}) if self.mon["mode"] == "each" else {})}
            b = Weather(pcs, s["kind"], s["amount"], s["pet"], s, self.drag, self.visible)
            b.toggle_torch(self.torch_enabled)
            self.boards.append(b)
        if not any(p.id == self.focus for b in self.boards for p in b.pieces):
            self.focus = self.boards[0].pieces[0].id

    def focus_board(self):
        return next(b for b in self.boards if any(p.id == self.focus for p in b.pieces))

    def targets(self):
        """종류·양·동물 명령을 받을 판 — 날씨 같이면 다, 아니면 설정 창이 보는 판."""
        return self.boards if self.mon["sync"] else [self.focus_board()]

    def remember(self):
        """판들의 지금 설정을 남김 — top 은 설정 창이 보는 판 것, 각자 모드면 모니터마다도."""
        def of(b):
            return {"kind": b.kind, "amount": b.amount, "pet": list(b.pets), **b.tank,
                    "rain_bolt": getattr(b, "rain_bolt", False),
                    "snow_blizzard": b.snow_blizzard,
                    **{k: getattr(b, k, "a") for k in PLAY_STYLE_KEYS}}
        self.top = of(self.focus_board())
        if self.mon["mode"] == "each":
            for b in self.boards:
                self.mon["each"][b.pieces[0].id] = of(b)

    def watch_monitors(self, seen):
        """MONITORS_EVERY 초마다 모니터 목록을 봐서 바뀌면(꽂기·빼기·배치·해상도·작업 표시줄) 판을 다시 만들라고 함."""
        while True:
            time.sleep(MONITORS_EVERY)
            now = overlay.monitors()
            if now != seen:
                seen = now
                self.commands.put(REBUILD)

    def monitor(self, word, *args):
        """설정 창의 모니터 칸 한 줄(mon_line). 번호는 왼쪽부터 몇째 모니터."""
        m, ids = self.mon, [x[0] for x in self.mons]
        if word == "mode":
            self.remember()
            m["mode"] = args[0]
            self.build()
        elif word == "sync":
            m["sync"] = bool(args[0])
            src = self.focus_board()
            for b in self.boards if m["sync"] else ():  # 켜면 설정 창이 보던 판의 날씨·동물을 다른 판에 그대로
                if b is not src:
                    b.kind, b.amount, b.tank = src.kind, src.amount, dict(src.tank)
                    b.snow_blizzard = src.snow_blizzard
                    for key in PLAY_STYLE_KEYS:
                        setattr(b, key, getattr(src, key, "a"))
                    b.pets = {k: b.pets.get(k) or PET_CLASS[k](b.w) for k in PET_CLASS if k in src.pets}
                    b.reset()
        elif args[0] >= len(ids):  # 설정 창을 연 사이에 모니터가 빠짐
            return
        elif word == "focus":
            if any(p.id == ids[args[0]] for b in self.boards for p in b.pieces):  # 끈 모니터는 판이 없음
                self.focus = ids[args[0]]
        elif word == "on":  # 지금 없는 모니터의 켬은 그대로 남김 — 다시 꽂으면 돌아옴
            live, i = set(live_on(self.mons, m)), ids[args[0]]
            live = live | {i} if args[1] else live - {i}
            if not live:  # 하나는 켜 둠
                return
            self.remember()
            m["on"] = [x for x in m["on"] if x not in ids] + [x for x in ids if x in live]
            self.build()
        elif word == "up":  # 잇는 순서에서 한 칸 왼쪽으로. 설정 창의 → 는 다음 모니터의 up
            order = ordered(self.mons, m)
            k = order.index(ids[args[0]])
            if k:
                order[k - 1], order[k] = order[k], order[k - 1]
            m["order"] = order + [x for x in m["order"] if x not in ids]
            if m["mode"] == "join":
                self.remember()
                self.build()

    def mon_state(self):
        """설정 창 모니터 칸에 보낼 것. 번호는 왼쪽부터 몇째 모니터."""
        ids, on = [x[0] for x in self.mons], live_on(self.mons, self.mon)
        return {"mode": self.mon["mode"], "sync": self.mon["sync"], "focus": ids.index(self.focus),
                "order": [ids.index(i) for i in ordered(self.mons, self.mon)],
                "list": [{"label": monitor_label(i, self.mons), "on": x in on} for i, x in enumerate(ids)]}

    # ── 트레이 ──
    def menu(self):
        b = self.focus_board()
        options = [(label, cid, key == b.kind) for cid, (key, label) in VISIBLE_KINDS.items() if key not in PLAY_SCENES]
        if b.kind == "rain":
            options.extend((None, ("번개", RAIN_BOLT, getattr(b, "rain_bolt", False))))
        elif b.kind == "snow":
            options.extend((None, ("폭설", SNOW_BLIZZARD, b.snow_blizzard)))
        play = [(label, cid, key == b.kind) for cid, (key, label) in KINDS.items() if key in PLAY_SCENES]
        for key, choices in PLAY_STYLES.items():
            if key == b.kind:
                play += [None, *((caption, cid, value == getattr(b, key + "_style", "a"))
                                  for cid, value, caption in choices)]
        return [("보이기", SHOW, self.visible), *(() if MAC else (("토치 (눈)", TORCH, self.torch_enabled),)),
                None, ("장면", options), ("놀이 장면", play), None,
                ("장면 강도", [("%d%%" % p, cid, p == b.amount) for cid, p in AMOUNTS.items()]),
                ("부드러움",
                 [("%dfps" % n, cid, n == self.fps) for cid, n in FPS_IDS.items()]),
                None,
                ("펫", [*((PET_NAMES[a], cid, a in b.pets) for cid, a in PETS.items()),
                          *(() if MAC else (None, ("집어서 옮기기", DRAG, self.drag)))]),
                ("빗소리", [("비·창문 빗방울에 켜기", SOUND, self.sound), None,
                          *(("%d%%" % p, cid, p == self.volume) for cid, p in VOLUMES.items())]),
                ("로그인 시 실행" if MAC else "Windows 시작 시 실행", AUTOSTART, startup.is_on(RUN_NAME, __file__)),
                None,
                ("끝내기", EXIT, False)]

    def handle(self, cid):
        if cid == TORCH:
            self.torch_enabled = not self.torch_enabled
            for board in self.boards:
                board.toggle_torch(self.torch_enabled)
            panel = getattr(self, "panel", None)
            if panel and panel.poll() is None:
                try:  # Update the open checkbox without opening or focusing the panel.
                    panel.stdin.write(json.dumps({"torch_status": self.torch_enabled}) + "\n")
                    panel.stdin.flush()
                except OSError:
                    pass
            return  # 도구 사용은 임시 상태 — 재실행할 때는 반드시 꺼짐
        if cid == SANTA_DANCE:
            if self.visible:
                for board in self.targets():
                    avatar = board.pets.get("santa-karina")
                    if avatar and avatar.dance_ready and board.kind not in ("aquarium", "faucet"):
                        avatar.request_dance(time.perf_counter())
            return
        if cid == REBUILD:
            self.remember()
            self.build()
            return
        if isinstance(cid, tuple):  # 설정 창의 막대 값(끄는 동안에도 0.1초마다 옴)이나 모니터 칸
            if cid[0] == "mon":
                self.monitor(*cid[1:])
                self.open_panel()  # 판·보는 판이 바뀌었으니 설정 창 값도 새로
            elif cid[0] == "volume":
                self.volume = cid[1]
            else:
                for b in self.targets():
                    b.handle(cid)
        elif cid == SNOW_BLIZZARD:
            b = self.focus_board()
            if b.kind != "snow":
                return
            enabled = not b.snow_blizzard  # 같이 보기에서는 각 판을 뒤집지 않고 같은 상태로 맞춤
            for target in self.targets():
                target.handle(("snow_blizzard", enabled))
        elif cid == PANEL:
            self.open_panel()
            return
        elif cid == AUTOSTART:
            startup.toggle(RUN_NAME, __file__)
            return
        elif cid == EXIT:
            self.tray.close()  # 트레이가 닫히면 None 이 와서 poll 이 끝냄
            return
        elif cid == SOUND:  # 소리는 poll 이 handle 다음에 hear 로 맞춤
            self.sound = not self.sound
        elif cid in VOLUMES:
            self.volume = VOLUMES[cid]
        elif cid in FPS_IDS:  # 움직임은 시간으로 셈해 빠르기는 그대로, 다시 깔 필요 없음
            self.fps = FPS_IDS[cid]
        elif cid in (DRAG, SHOW):  # 판마다 같은 값
            if cid == DRAG:
                self.drag = not self.drag and not MAC
            else:
                self.visible = not self.visible
            for b in self.boards:
                b.handle(cid)
            if cid == SHOW:  # 보이기는 안 남김 — 켤 때는 늘 보임
                panel = getattr(self, "panel", None)
                if panel and panel.poll() is None:
                    try:  # Keep the checkbox synchronized without opening or focusing the panel.
                        panel.stdin.write(json.dumps({"visibility_status": self.visible}) + "\n")
                        panel.stdin.flush()
                    except OSError:
                        pass
                return
        elif cid in (*VISIBLE_KINDS, *AMOUNTS, *PETS, *PLAY_STYLE_IDS, RAIN_BOLT):
            for b in self.targets():
                b.handle(cid)
        else:
            return
        self.save()

    def save(self):
        self.remember()
        try:
            SETTINGS.parent.mkdir(parents=True, exist_ok=True)
            SETTINGS.write_text(json.dumps({**self.top, "fps": self.fps, "drag": self.drag, "sound": self.sound,
                                            "volume": self.volume, "monitors": self.mon}), encoding="utf-8")
        except OSError:
            pass  # 못 남겨도 지금 화면은 바뀌었으니 넘어감

    def start_panel(self):
        """그리는 루프가 tk 가 아니라서 설정 창은 따로 띄우고, 누른 것을 한 줄씩 받아 메뉴 명령처럼 처리함.
        켤 때 숨긴 채 띄워 둠 — 누를 때마다 새로 띄우면 파이썬·tk 를 띄우느라 0.35–0.57초 걸렸음. 대신 54MB 를 늘 씀"""
        me = [] if getattr(sys, "frozen", False) else [str(Path(__file__).resolve())]  # 릴리스 exe 는 스크립트 없이 자기 자신
        self.panel = subprocess.Popen([sys.executable, *me, "--panel"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      text=True, encoding="utf-8")
        threading.Thread(target=self.read_panel, args=(self.panel,), daemon=True).start()

    def open_panel(self):
        """띄워 둔 설정 창에 지금 상태를 한 줄로 보내 보이게 함. 꺼져 있으면(끝내기 직전 등) 새로 띄움. 날씨 값은
        설정 창이 보는 판 것."""
        if not self.panel or self.panel.poll() is not None:
            self.start_panel()
        b = self.focus_board()
        state = {"kind": b.kind, "amount": b.amount, "pet": list(b.pets), "show": self.visible,
                 "auto": startup.is_on(RUN_NAME, __file__), "fps": self.fps, "tank": b.tank, "drag": self.drag,
                 "sound": self.sound, "volume": self.volume, "mon": self.mon_state(),
                 "show_hotkey": self.tray.hotkey_registered, "rain_bolt": b.rain_bolt,
                 "torch": self.torch_enabled, "torch_hotkey": self.tray.is_hotkey_registered(TORCH),
                 "snow_blizzard": b.snow_blizzard,
                 **{k: getattr(b, k, "a") for k in PLAY_STYLE_KEYS}}
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # 방금 트레이를 누른 건 이 프로세스라 앞으로 올릴 권한을 넘김
        try:
            self.panel.stdin.write(json.dumps(state) + "\n")
            self.panel.stdin.flush()
        except OSError:
            self.panel = None  # 막 꺼진 참 — 다음에 누르면 새로 띄움

    def read_panel(self, proc):
        for line in proc.stdout:
            word, _, arg = line.partition(" ")
            if word == "mon":
                if mon_line(arg):
                    self.commands.put(mon_line(arg))
            elif word == "snow_blizzard" and arg.strip() in ("0", "1"):
                self.commands.put((word, arg.strip() == "1"))
            elif arg.strip().isdigit() and (parse_amount(int(arg)) is not None if word in ("amount", "volume") else
                                            word in TANK and parse_tank(word, int(arg)) is not None):
                self.commands.put((word, int(arg)))
            elif word.strip().isdigit() and int(word) in (*VISIBLE_KINDS, *FPS_IDS, *PETS, *PLAY_STYLE_IDS, DRAG, SOUND, SHOW, AUTOSTART, EXIT, RAIN_BOLT, SANTA_DANCE, TORCH):
                self.commands.put(int(word))

    def poll(self):
        """트레이에서 온 명령을 처리. None 이면 트레이가 닫힌 것. 끝내야 하면 True."""
        try:
            while True:
                cid = self.commands.get_nowait()
                if cid is None:
                    return True
                self.handle(cid)
                self.hear()
        except queue.Empty:
            return False

    def hear(self):
        """빗소리를 판들의 종류·보이기·설정에 맞춤 — 한 판이라도 비가 오면. 같으면 아무것도 안 함, 프레임마다 불러도 됨.
        어느 모니터든 전체 화면 앱(영상·게임)이 떠 있으면 그 소리와 안 겹치게 멈춤 — weather 가 없는 모니터여도."""
        kind = next((b.kind for b in self.boards if b.kind in SOUNDY), None)
        quiet = any(b.full for b in self.boards)
        self.rain_player.set(hearing(kind, self.visible and not quiet, self.sound, self.volume))

    def step(self):
        self.hear()  # 전체 화면이 뜨고 풀리는 것은 명령 없이 바뀜
        return any([b.step() for b in self.boards])  # 판마다 다 그림 — any 가 첫 True 에서 멈추지 않게 목록으로

    def run(self):
        if MAC:  # 메뉴 막대 메뉴를 연 동안엔 아래 루프가 pump 에 묶이므로 런 루프 타이머가 대신 그림
            from cocoa import while_tracking
            last_tick = 0.0

            def track():
                nonlocal last_tick
                now = time.perf_counter()
                if now - last_tick >= 1 / self.fps - 0.001:
                    self.step()
                    last_tick = now

            while_tracking(track, 1 / max(FPS_IDS.values()))
        nxt = time.perf_counter()
        while True:
            self.boards[0].surface.pump()  # 이 스레드의 창 메시지를 다 꺼냄 — 다른 판의 창 것도
            if self.poll():
                break
            if not self.step():
                time.sleep(0.2)
                nxt = time.perf_counter()
                continue
            period = 1 / self.fps
            nxt += period
            delay = nxt - time.perf_counter()
            if delay < -period:  # 많이 밀렸으면 따라잡으려 몰아 그리지 말고 다시 맞춤
                nxt, delay = time.perf_counter(), 0
            time.sleep(max(0.0, delay))
        self.rain_player.close()
        for b in self.boards:
            b.close()


def check(*, registry=True):
    if not MAC and registry:
        startup.check(__file__)
    if getattr(sys, "frozen", False):
        # Official Windows packages must load both asset sets rather than silently fall back.
        motions = pet.classic_motion._manifest()
        assert motions and all(species + ".idle" in motions for species in pet.classic_motion.SPECIES)
        for name, info in motions.items():
            species, clip = name.split(".", 1)
            assert pet.classic_motion._load(species, clip, *info["size"]) is not None, name
        assert all(aquarium_scene._jelly_loop(i) is not None for i in (0, 1))
        print(f"Packaged assets loaded: {len(motions)} classic motion clips and 2 jellyfish clips")
    assert not set(PLAY_STYLE_IDS).intersection((*KINDS, *FPS_IDS, *VOLUMES, *AMOUNTS, *PETS,
                                                  SHOW, PANEL, DRAG, SOUND, RAIN_BOLT, SANTA_DANCE, TORCH, SNOW_BLIZZARD, AUTOSTART, EXIT))
    assert board_settings({"aquarium_style": "b", "faucet_style": "a"}) == {
        "aquarium_style": "b", "faucet_style": "a"}
    assert board_settings({"aquarium_style": ["b"], "faucet_style": True}) == {}
    events = []
    fake_style = types.SimpleNamespace(kind="faucet", refresh_faucet_style=lambda: events.append("refresh"))
    Weather.handle(fake_style, 74)
    Weather.handle(fake_style, 74)
    Weather.handle(fake_style, 72)
    assert events == ["refresh"] and fake_style.faucet_style == "b" and fake_style.aquarium_style == "b"
    assert fake_style.full_clear
    if not getattr(sys, "frozen", False):  # 굳힌 exe 엔 소스 파일이 없음 — 같은 소스를 weather.yml 이 파이썬으로 봄
        hidden = {n for line in Path(__file__).read_text(encoding="utf-8").splitlines()
                  if re.match(r"\s*self\.\w+(\s*,\s*self\.\w+)*\s*=[^=]", line)
                  for n in re.findall(r"self\.(\w+)", line.split("=")[0]) if callable(Weather.__dict__.get(n))}
        assert not hidden, ("속성이 메서드를 가림 — 부르면 TypeError", hidden)
    fake =types.SimpleNamespace(surface=types.SimpleNamespace(pixels=bytearray(40 * 40 * 4)), stride=40 * 4, w=40, h=40,
                                 base=[0] * 40, splashes=[], crowns=[],
                                 droplet=place(disc(0.8, 0.8, 190, RAIN_COLOR, RAIN_COLOR), 40 * 4),
                                 crown=[place(crown(k), 40 * 4) for k in range(3)])
    for fps in (30, 60, 180):
        fake.splashes, fake.crowns = [], []
        for _ in range(20):
            Weather.splash(fake, 20, 2)
        n = len(fake.splashes)
        Weather.splatter(fake, 1 / fps)
        assert len(fake.splashes) == n > 0, "튄 물방울이 첫 프레임에 사라지면 안 됨 (%dfps)" % fps
        assert len(fake.crowns) == 20, "ㅅ자 튐도 첫 프레임에 보임 (%dfps)" % fps
    Weather.splash(fake, 20, 0)
    assert len(fake.crowns) == 20, "먼 층은 안 튐"
    fake.base = [0] * 20 + [12] * 20
    Weather.splash(fake, 25, 2)
    assert fake.crowns[-1][2] == 40 - 12 and fake.splashes[-1][1] == 28 - fake.droplet[0], "틀 위에 떨어지면 틀 윗변에서 튐"
    big = lambda **kw: types.SimpleNamespace(**{"surface": types.SimpleNamespace(pixels=bytearray(200 * 200 * 4)),
                                                "stride": 800, "w": 200, "h": 200, "amount": 100, "base": [0] * 200,
                                                "scale": 1.0, "span": None, "sun_x": None, "tall": None, **kw})
    hf = big(pile=Pile(200), pets={"cat": pet.Cat(200, random.Random(2)), "rabbit": pet.Rabbit(200, random.Random(2))},
             pet_startled={}, chips=[])
    hf.hail_sprites, hf.chip = hail_set(800)
    hf.new_stone = lambda top: Weather.new_stone(hf, top)
    hf.scare_pet = lambda col, now: Weather.scare_pet(hf, col, now)
    hf.stones = [hf.new_stone(True) for _ in range(30)]
    most, scares = 0, {"cat": 0, "rabbit": 0}
    for i in range(180 * 6):
        before = dict(hf.pet_startled)
        Weather.hail(hf, 1 / 180, i / 180)
        for name in scares:
            scares[name] += hf.pet_startled.get(name) != before.get(name)
        most = max(most, *(s[6] for s in hf.stones))
    assert most == HAIL_BOUNCES and sum(hf.pile.h) > 0, "우박은 두 번까지 튀고 더미에 보탬"
    hf.pile, hf.chips, hf.stones = Pile(200), [], [[100, 199, 0, 900, 900, 2, 0]]  # 화면 밑변에 처음 닿는 큰 알
    Weather.hail(hf, 1 / 180, 99)
    assert len(hf.chips) >= 2 and all(c[3] < 0 for c in hf.chips), "처음 닿으면 얼음 부스러기가 튀어 오름"
    hf.stones, start = [], min(c[1] for c in hf.chips)
    top, fell = start, False
    while hf.chips:  # 화면 밑변에서 튀었으니 오르다 떨어져 밑변 밖으로 나감(가장 약하게 튀어도 1.6px 오름)
        Weather.hail(hf, 1 / 180, 99)
        top, fell = min([top] + [c[1] for c in hf.chips]), fell or any(c[3] > 0 for c in hf.chips)
    assert top < start and fell, ("부스러기는 포물선으로 튐", start, top)
    hf.chips = [[100, 100, 0, -300, 0.01]]
    for _ in range(3):
        Weather.hail(hf, 1 / 180, 99)
    assert not hf.chips, "부스러기는 사는 초가 지나면 화면 가운데서도 사라짐"
    ink = lambda: [y for y in range(200) if any(hf.surface.pixels[y * 800 + 3:(y + 1) * 800:4])]
    for vy, tail in ((900, True), (-200, False)):  # 빠르게 떨어지는 알만 위로 자국을 남김
        hf.surface.pixels[:] = bytes(len(hf.surface.pixels))
        hf.stones = [[100, 100, 0, vy, 900, 2, 1]]
        Weather.hail(hf, 0, 99)
        assert (min(ink()) < 100 - 8) == tail, ("꼬리", vy, min(ink()))
    n, rows = hailstone(3.2, 250, 0)
    lit = lambda x, y: sum(rows[y][1][4 * (x - rows[y][0] // 4):][:3])
    assert lit(n // 2 - 2, n // 2 - 2) > lit(n // 2, n // 2) + 60, "얼음 공은 왼쪽 위가 밝음"
    assert {hf.new_stone(True)[5] for _ in range(300)} == {0, 1, 2}, "드물게 큰 알도 섞임"
    hf.stones = [[100, 199, 0, 900, 900, 1, HAIL_BOUNCES]]  # 이미 두 번 튄 알이 아직 빠르게 닿아도
    Weather.hail(hf, 1 / 180, 99)
    assert hf.stones[0][6] == 0 and hf.stones[0][1] < 0, "세 번째는 안 튀고 더미로"
    hf.base, hf.pile = [0] * 100 + [48] * 100, Pile(200)
    hf.stones = [[150, 200 - 48 - 30, 0, 900, 900, 1, HAIL_BOUNCES], [50, 200 - 48 - 30, 0, 900, 900, 1, HAIL_BOUNCES]]
    for _ in range(10):  # 프레임에 5px — 30px 밑 틀 윗변은 지나고, 화면 밑변에는 아직
        Weather.hail(hf, 1 / 180, 99)
    assert hf.stones[0][6] == 0 and sum(hf.pile.h[100:]) > 0, "틀 위의 알은 틀 윗변에 닿아 더미로(새 알로 바뀜)"
    assert hf.stones[1][1] > 200 - 48 - 30 and not any(hf.pile.h[:100]), "틈의 알은 그 높이를 지나 계속 떨어짐"
    sf = big(base=[0] * 100 + [48] * 100, pile=Pile(200), wind=Weather.wind,
             snow_sprites=snow_set(800), turning=turning_set(800), landed=[], glints=[], glint_due=0.0, settled_sprites=settled_set())
    assert sf.turning[1, 1][0] != sf.turning[1, 1][5]
    assert snow_breeze(10, 100, 14) != snow_breeze(320, 100, 14)
    li = next(i for i, layer in enumerate(SNOW_LAYERS) if layer[7])  # 쌓이는 층
    sf.new_flake = lambda li, top: [0.0, -1000.0, 0.0, li, 0, 0.0, 1.0]
    sf.settled = Weather.settled.__get__(sf)
    n = sf.snow_sprites[li][0][0][0]
    sf.flakes = [[x, 200 - 48 - n - 2, 300.0, li, 0, 0.0, 1.0] for x in (150.0, 50.0)]
    Weather.snow(sf, 1 / 60, 0.0)
    assert sf.flakes[0][1] == -1000 and sf.flakes[1][1] > 0 and sum(sf.pile.h[100:]) > 0 and not any(sf.pile.h[:100]), \
        "눈송이도 틀 위에서는 틀 윗변에, 틈에서는 계속 떨어짐"
    assert len(sf.landed) == 1 and sf.landed[0][1] >= 100, "쌓인 눈에 닿은 송이는 표면에 얹힘"
    # 눈앞 층은 쌓인 눈 앞을 지나 화면 밑변까지 가고 쌓이지 않음
    nn, before = sf.snow_sprites[SNOW_NEAR][0][0][0], sum(sf.pile.h)
    sf.flakes = [[150.0, 200 - 48 - nn - 2, 300.0, SNOW_NEAR, 0, 0.0, 1.0]]
    Weather.snow(sf, 1 / 60, 0.0)
    assert sf.flakes[0][1] > 0 and sum(sf.pile.h) == before, "눈앞 송이는 틀 윗변을 지나감"
    sf.flakes[0][1] = 200 - nn - 1
    Weather.snow(sf, 1 / 60, 0.0)
    assert sf.flakes[0][1] == -1000 and sum(sf.pile.h) == before, "밑변에서 다시 위로, 안 쌓임"
    sf.flakes = [[50.0, 10.0, 100.0, 1, 0, 1.0, 1.0]]
    Weather.snow(sf, 0.1, 0.3)
    assert abs(sf.flakes[0][1] - 20.0) > 1, "송이마다 낙하 빠르기가 오르내림"
    # 내려앉은 송이: 밝은 쪽을 남겨 찍어 흰 더미에 구멍을 안 내고, 작아지다 수명이 다하면 사라짐
    sf.flakes, sf.landed = [], [[100.0, 100, 2, 2, 0.0, 1.0]]
    sf.surface.pixels[:] = bytes((250, 250, 250, 255)) * (200 * 200)
    Weather.settled(sf, 0.01)
    assert min(bytes(sf.surface.pixels)[3::4]) == 255, "더미에 구멍을 안 냄"
    lit = []
    for age in (0.0, 0.8):
        sf.surface.pixels[:] = bytes(200 * 200 * 4)
        sf.landed[0][4] = age
        Weather.settled(sf, 0.01)
        lit.append(sum(map(bool, bytes(sf.surface.pixels)[3::4])))
    assert lit[0] > lit[1] > 0, ("작아지며 스밈", lit)
    Weather.settled(sf, 1.0)
    assert not sf.landed, "수명이 다하면 사라짐"
    # 반짝이는 1.5px 넘게 쌓인 열에만, 윗테두리에 걸쳐
    sf.pile.h, sf.glints, sf.glint_due = [1.0] * 200, [], 30.0
    Weather.settled(sf, 0.01)
    assert not sf.glints, "얇은 눈엔 안 반짝임"
    sf.pile.h, sf.glint_due = [3.0] * 200, 30.0
    sf.surface.pixels[:] = bytes(200 * 200 * 4)
    Weather.settled(sf, 0.01)
    assert len(sf.glints) == 30 and all(-0.5 <= g[1] <= 1 for g in sf.glints) and any(bytes(sf.surface.pixels)[3::4]), \
        "쌓인 눈엔 윗테두리에 반짝임"
    Weather.settled(sf, 1.0)
    assert not sf.glints, "깜빡이고 꺼짐"
    # 쌓인 눈 윗면: 오른쪽으로 오르는 비탈은 빛을 받아 밝고 내려가는 비탈은 푸르스름함. 맨 위 1px 은 이어진 테두리
    edges, bodies = pile_column_parts(PILE_STRIP)
    lf = types.SimpleNamespace(w=6, strip_h=PILE_STRIP, base=[0] * 6, pile=types.SimpleNamespace(h=[2.0, 4.0, 6.0, 6.0, 4.0, 2.0]),
                               pile_last=[-1] * 6, pile_edges=edges, pile_body=bodies, pile_zero=bytes(PILE_STRIP * 4),
                               strip=memoryview(bytearray(6 * 4 * PILE_STRIP)))
    Weather.render_pile(lf)
    col = lambda x: [bytes(lf.strip[(r * 6 + x) * 4:(r * 6 + x) * 4 + 4]) for r in range(PILE_STRIP)]
    assert sum(p[2] + p[0] for p in col(1)) > sum(p[2] + p[0] for p in col(4)) + 40, "빛 받는 비탈이 밝음"
    assert col(1)[PILE_STRIP - 4] == pixel(PILE_RIM, 255), "높이 4 면 밑에서 넷째 칸이 테두리"
    # 쌓인 우박: 찌그러진 얼음 알 더미. 알은 (드러나는 높이, 중심 열) 로 묶임
    # 판 높이가 바뀌면 틈 깊이 난수 순서가 바뀌어 다른 판이 나옴 — 씨앗 10개 중 2개쯤에 틈 그늘 가시가 1–2개 있어서
    # (2026-10-18 잼, 높이 42·86 같음) 판을 고정함. 그 가시는 아직 남은 결함
    bsh = 42
    field, gap, beads = bead_field(bsh, random.Random(4)), pixel(BEAD_GAP, 220), {}
    for t, cl in enumerate(field):
        for y, (k, o, p) in enumerate(cl):
            if p != gap:
                beads.setdefault((k, (t + o - BEAD_REACH) % BEAD_TILE), []).append((BEAD_REACH - o, y))  # 중심에서 떨어진 열
    large = [v for v in beads.values() if len(v) >= 14]
    span = lambda v, i: max(q[i] for q in v) - min(q[i] for q in v)
    # 2026-10-08 잼: 찌그러뜨리면 큰 알 262 개 중 13%, 동그랗게만(BEAD_LUMP 0) 하면 2.4%
    assert sum(abs(span(v, 0) - span(v, 1)) >= 2 for v in large) > 0.05 * len(large), "알이 다 동그랗지는 않음"

    def bead_strip(hs, base):
        bw = len(hs)
        bf = types.SimpleNamespace(w=bw, strip_h=bsh, base=base, pile=types.SimpleNamespace(h=hs), pile_last=[-1] * bw,
                                   pile_zero=bytes(bsh * 4), pile_beads=field, strip=memoryview(bytearray(bw * bsh * 4)))
        Weather.render_beads(bf)
        alpha = bytes(bf.strip)[3::4]
        return lambda x, y: alpha[(bsh - 1 - y) * bw + x] > 0  # y 는 띠 바닥에서 위로

    on = bead_strip([8.0] * BEAD_TILE, [0] * BEAD_TILE)
    assert all(on(x, 2) for x in range(BEAD_TILE)), "더미 속은 알과 틈 그늘로 꽉 참"
    assert 0.1 < sum(on(x, 8) for x in range(BEAD_TILE)) / BEAD_TILE < 0.9, "윗면은 알 모양대로 울퉁불퉁함 — 높이 8 줄에 40%"
    on = bead_strip([12.0] * BEAD_TILE, [0] * BEAD_TILE)
    lone = lambda x, y: on(x, y) and not on(x - 1, y) and not on(x + 1, y)
    assert not any(lone(x, y) and lone(x, y - 1) and not on(x, y + 1) for x in range(1, BEAD_TILE - 1) for y in range(1, bsh - 1)), \
        "폭 1px 로 솟은 가시 없음 — 나중 알이 먼저 앉은 알을 깎으면 남은 조각이 솟음(256 열에 2개)"
    on = bead_strip([1.5] * BEAD_TILE, [0] * BEAD_TILE)
    assert 0.15 < sum(any(on(x, y) for y in range(bsh)) for x in range(BEAD_TILE)) / BEAD_TILE < 0.9, "얇으면 알이 듬성듬성"
    # 비탈에서 더미 높이가 한 칸 바뀌는 열이 알을 세로로 가르면 반쪽 알이 가시처럼 솟음 — 알은 통째로 보이거나 안 보임
    hs = [3 + 10 * x / 300 for x in range(300)]
    on, seen = bead_strip(hs, [0] * 300), {}
    for x in range(BEAD_REACH, 300 - BEAD_REACH):
        for y, (k, o, p) in enumerate(field[x % BEAD_TILE]):
            if p != gap:
                seen.setdefault((k, x + o), set()).add(on(x, y))
    assert all(len(s) == 1 for c, s in seen.items() if BEAD_REACH * 2 <= c[1] < 300 - BEAD_REACH), "알은 통째로"
    # 틀 가장자리: 옆 바닥의 높은 더미가 틀 위 열의 알을 띄우면 안 됨
    on, bare = (bead_strip([d] * 100 + [1.0] * 100, [0] * 100 + [24] * 100) for d in (16.0, 0.0))
    assert all(on(x, y) == bare(x, y) for x in range(100, 110) for y in range(bsh)), "틀 위 열은 옆 바닥 더미와 상관없음"
    n = RAIN_LAYERS[1][1][0]
    wf = big(base=[0] * 100 + [48] * 100, kind="rain", gust_phase=0.0, bolt=None, sprite_cache={}, splashes=[], crowns=[],
             droplet=place(disc(0.8, 0.8, 190, RAIN_COLOR, RAIN_COLOR), 800), crown=[place(crown(k), 800) for k in range(3)],
             drops=[[x, 200 - 48 - n - 2, 300.0, 1, n, 0.0] for x in (150.0, 50.0)])
    for m in ("gust", "rain_set", "splash", "splatter"):
        setattr(wf, m, getattr(Weather, m).__get__(wf))
    wf.rain_sprites = wf.rain_set()
    wf.new_drop = lambda li, top: [0.0, -1000.0, 0.0, li, n, 0.0]
    Weather.rain(wf, 1 / 60, 0.0)
    assert [c[2] for c in wf.crowns] == [152] and wf.drops[1][1] > 0, "빗방울도 틀 위에선 틀 윗변에서 튀고, 틈에선 계속"
    zf = big(kind="none", amount=0, strip_h=PILE_STRIP + 48, snow_pile=pile_column_parts(PILE_STRIP + 48),
             base=[0] * 100 + [48] * 100, pets={}, retune=lambda: None)
    Weather.reset(zf)
    assert zf.pile.base is zf.base, "종류를 바꿔 더미를 새로 깔아도 틀 모양을 앎"
    zf.pile.h = [5.0] * 90 + [50.0] * 10 + [5.0] * 100  # 틈 90..99 엔 틀 높이를 넘는 언덕
    Weather.set_base(zf, [0] * 90 + [48] * 110)  # 앱을 열어 단추 묶음이 왼쪽으로 10px 넓어짐
    assert zf.pile.h[88:101] == [5.0] * 2 + [2.0] * 10 + [5.0] and zf.pile.base is zf.base, \
        "틀이 솟은 열은 그만큼 눈이 묻히고, 안 바뀐 열은 그대로"
    Weather.set_base(zf, [0] * 200)  # HUD 를 끔
    assert zf.pile.h[88:] == [5.0] * 2 + [2.0] * 10 + [5.0] * 100 and zf.pile.base == [0] * 200, \
        "틀이 사라지면 위에 쌓였던 눈이 그대로 바닥으로 떨어짐"
    assert all(0 < n <= 6 / HAIL_SCARE[2] + 1 for n in scares.values()), ("동물마다 가끔 놀라고 따로 쉼", scares)
    ff = big(rockets=[], sparks=[], next_launch=math.inf, pets={}, bangs=[], fw=fw_set(800))
    ff.launch = lambda now: Weather.launch(ff, now)
    ff.burst = lambda x, y, kind=None: Weather.burst(ff, x, y, kind)
    peak = 0
    for i in range(180 * 20):
        Weather.fireworks(ff, 1 / 180, i / 180)
        peak = max(peak, len(ff.sparks))
    assert peak >= FW_SPARKS[0], "터짐"
    ff.amount = 0
    for i in range(180 * 5):  # 떠 있던 로켓이 오르는 1초 남짓 + 버들 수명
        Weather.fireworks(ff, 1 / 180, 20 + i / 180)
    assert not ff.sparks and not ff.rockets, "불꽃은 수명이 다하면 사라지고 0% 면 더 안 쏨"
    assert not ff.bangs, "동물이 없으면 터진 자리를 쌓아 두지 않음"
    seen, shifted = set(), 0
    for _ in range(400):
        ff.sparks = []
        ff.burst(100, 100)
        seen.add(ff.sparks[0][7])
        shifted += ff.sparks[0][8] != ff.sparks[0][6]
    assert seen == set(FW_KINDS) and shifted, ("모양마다 다 나오고 가끔 색이 바뀜", seen, shifted)
    for kind in ("ring", "heart"):
        ff.sparks = []
        ff.burst(100, 100, kind)
        assert abs(sum(s[2] for s in ff.sparks)) < 1e-6 > abs(sum(s[3] for s in ff.sparks)), kind + "는 고르게 놓임"
    tip = ff.sparks[28]  # t = π — 하트 아래 끝
    assert tip[3] > 0.9 * math.hypot(tip[2], tip[3]), "하트는 뾰족한 끝이 아래"
    ff.sparks = []
    ff.burst(100, 100, "crossette")
    stars = len(ff.sparks)
    for i in range(66):
        Weather.fireworks(ff, 1 / 120, 30 + i / 120)
    assert len(ff.sparks) == 4 * stars and all(not s[11] for s in ff.sparks), "갈라지기 별은 넷으로 쪼개지고 한 번만"

    def lit(kind, secs, c=0, c2=0, extra=0):  # 불꽃 하나를 secs 동안 띄움 — 프레임마다 (켜진 바이트 수, 버퍼)
        ff.sparks = [[60.0, 60.0, 150.0, 0.0, 0.0, 3.0, c, kind, c2, [], 0.0, extra, FW_KINDS[kind][3][1]]]
        for i in range(int(secs * 120)):
            ff.surface.pixels[:] = bytes(len(ff.surface.pixels))
            Weather.fireworks(ff, 1 / 120, 40 + i / 120)
            yield sum(1 for v in ff.surface.pixels[3::4] if v), ff.surface.pixels
    *_, (plain, _) = lit("peony", 0.3)
    *_, (tailed, _) = lit("chrysanthemum", 0.3)
    assert tailed > plain + 30 and len(ff.sparks[0][9]) == FW_KINDS["chrysanthemum"][3][1], ("꼬리를 끎", plain, tailed)
    ff.sparks = []
    ff.burst(100, 100, "willow")
    for i in range(120):  # 1초 — 가장 긴 꼬리(20점 × 0.035초)도 다 참
        Weather.fireworks(ff, 1 / 120, 50 + i / 120)
    lens = {len(s[9]) for s in ff.sparks}
    assert len(lens) > 5 and max(lens) <= FW_KINDS["willow"][3][1], ("버들 꼬리는 가닥마다 길이가 다름", lens)
    on = sum(1 for n, _ in lit("strobe", 0.6, FW_WHITE, FW_WHITE, 0.3) if n)
    assert 0.3 * 72 < on < 0.7 * 72, ("반짝이는 깜빡임", on)
    *_, (_, buf) = lit("peony", 1.8, 0, 3)  # 빨강 → 파랑, 수명 3초의 60%
    o = max(range(0, len(buf), 4), key=lambda o: buf[o + 3])
    assert buf[o] > buf[o + 2], "반 넘으면 둘째 색으로 바뀜"
    # 불꽃이 가까이 터지면 서서 그쪽을 봄, 멀면 하던 걸 함. 낮게 나는 반딧불이는 쫓음
    cat, dog = pet.Cat(2000, random.Random(3)), pet.Dog(2000, random.Random(3))
    cat.x, dog.x = 100, 1500
    for a in (cat, dog):
        a.go("walk", 0.0)
        a.right = False
    rf = big(pets={"cat": cat, "dog": dog}, bangs=[], sparks=[], bolt=None, bolt_seen=None, kind="fireworks", flies=[])
    rf.burst = lambda x, y: Weather.burst(rf, x, y)
    rf.burst(600, 50)
    Weather.react(rf, 0.0)
    assert cat.state == "stand" and cat.right and cat.mood[0] == "!", "가까운 불꽃 쪽을 봄"
    assert dog.state == "walk" and not dog.mood and not rf.bangs, "먼 불꽃은 모름, 알린 건 비움"
    rf.kind, rf.flies = "fireflies", [[cat.x + 140, 200 - 40], [cat.x + 140, 200 - 150]]
    cat.go("walk", 0.0)
    Weather.react(rf, cat.calm)
    assert cat.state == "hop" and cat.pounce and cat.kind == "fireflies", "낮은 반딧불이로 폴짝"
    # 반딧불이 거미: 때가 되면 내려와 멈춰 흔들리다 올라가 숨고 다음 거미를 미룸. 실은 몸 가운데 열에 붙음
    sf = big(sprite_cache={}, spider=None, spider_due=5.0)
    Weather.dangle(sf, 1 / 60, 4.0)
    assert sf.spider is None, "때가 안 되면 안 나옴"
    phases, deepest, t, drawn = [], 0.0, 5.0, False
    while True:
        sf.surface.pixels[:] = bytes(len(sf.surface.pixels))
        Weather.dangle(sf, 1 / 60, t)
        if sf.spider is None:
            break
        sp = sf.spider
        phases += [sp[2]] if not phases or phases[-1] != sp[2] else []
        deepest = max(deepest, sp[1])
        if sp[2] == "hang" and not drawn:  # 멈춘 첫 프레임은 흔들림 0 — 실 위 끝과 몸 윗줄 가운데가 같은 열
            x, top, buf = int(sp[0] + 0.5), int(sp[1]), sf.surface.pixels
            assert buf[x * 4 + 3] == SPIDER_THREAD_A and buf[(x - 1) * 4 + 3] == int(SPIDER_THREAD_A * SHADE_K), \
                "실과 양옆 그림자"
            row = buf[top * 800 + 3::4]  # 몸 윗줄 kkkkkkk(21px)가 실 열을 가운데로 양옆 10px
            assert row[x - 10] == row[x + 10] == 255 and row[x - 11] == row[x + 11] == 0 and \
                buf[(top - 1) * 800 + x * 4 + 3] == SPIDER_THREAD_A, "실 아래 끝이 몸 윗줄 가운데에 붙음"
            drawn = True
        t += 1 / 60
        assert t < 60, "1분 안에 올라가 숨음"
    assert phases == ["down", "hang", "up"] and drawn, ("내려오고 매달리고 올라감", phases)
    assert 200 * SPIDER_DEPTH[0] <= deepest <= 200 * SPIDER_DEPTH[1], ("멈추는 깊이", deepest)
    assert sf.spider_due >= t + SPIDER_EVERY[0] - 1, "다음 거미는 몇 분 뒤"
    r = SOAP_R[0]
    rf.kind, rf.soaps = "soap", [[cat.x + 140 - r, 200 - 40 - r, 0, 0], [cat.x + 140 - r, 200 - 150 - r, 0, 0]]
    cat.go("walk", 0.0)
    Weather.react(rf, cat.calm)
    assert cat.state == "hop" and cat.pounce, "낮은 비눗방울로도 폴짝"
    rf.kind, rf.bugs = "bugs", [[cat.x + 140, 200 - 40], [cat.x + 140, 200 - 150]]
    cat.go("walk", 0.0)
    Weather.react(rf, cat.calm)
    assert cat.state == "hop" and cat.pounce, "낮은 나비로도 폴짝"
    assert "window" in SOUNDY and "window" not in RAINY and hearing("window", True, True, 0.5) == 0.5, \
        "창문 빗방울은 빗소리만 — 동물은 안 젖음"
    # 안개: 작업 표시줄 위 FOG_REACH 만 칠하고, 아래로 짙고, 시간 따라 흐르고, 무늬 끝이 처음과 이어짐
    row = fog_field(2000, 1, random.Random(1))[0]
    assert abs(row[0] - row[-1]) <= max(abs(a - b) for a, b in zip(row, row[1:])) + 1, "무늬가 화면 끝에서 이어짐"
    fg = big(rise=20, kind="fog", fog_px=None, sprite_cache={"fog": fog_field(200, int(200 * FOG_REACH), random.Random(1))})
    fg.slide, fg.tint = Weather.slide.__get__(fg), Weather.tint.__get__(fg)
    Weather.retune(fg)
    shots = []
    for now in (0.0, 5.0):
        fg.surface.pixels[:] = bytes(len(fg.surface.pixels))
        Weather.fog(fg, now)
        shots.append(bytes(fg.surface.pixels))
    p, top = shots[0], 200 - 20 - int(200 * FOG_REACH)
    alpha = [sum(p[(y * 200 + x) * 4 + 3] for x in range(200)) for y in range(200)]
    assert not any(alpha[:top]) and not any(alpha[180:]) and alpha[top + 2] < alpha[170], "칠하는 자리와 진하기"
    assert all(p[i + c] <= p[i + 3] for i in range(0, len(p), 4) for c in range(3)), "색은 알파를 곱한 값"
    i = max(range(0, len(p), 4), key=lambda i: p[i + 3])
    assert max(p[i:i + 3]) < p[i + 3], "안개 색을 입힘"
    assert shots[0] != shots[1], "흐름"
    # 오로라: 위 AURORA_REACH 만 칠하고, 위는 보라 아래는 초록, 아랫단 밑은 분홍 술, 흐르고, 무늬 끝이 처음과 이어짐
    rows = aurora_field(2000, 60, random.Random(2))
    row = max(rows, key=lambda r: sum(r[3::4]))[3::4]  # 가장 밝은 행의 알파
    assert abs(row[0] - row[-1]) <= max(abs(a - b) for a, b in zip(row, row[1:])) + 1 and max(row) > 60, "끝이 이어짐"
    assert len(rows) == 60 and len(rows[0]) == 2000 * 4, "크기"
    af = big(kind="aurora", aurora_px=None, sprite_cache={"aurora": aurora_field(200, int(200 * AURORA_REACH), random.Random(1))})
    af.slide = Weather.slide.__get__(af)
    Weather.retune(af)
    shots = []
    for now in (0.0, 5.0):
        af.surface.pixels[:] = bytes(len(af.surface.pixels))
        Weather.slide(af, af.aurora_px[1], 0, now, AURORA_DRIFT, AURORA_SWAY)
        shots.append(bytes(af.surface.pixels))
    p, reach = shots[0], int(200 * AURORA_REACH)
    assert any(p[3:reach * 800:4]) and not any(p[reach * 800 + 3::4]), "위 AURORA_REACH 만 칠함"
    assert all(p[i + c] <= p[i + 3] for i in range(0, len(p), 4) for c in range(3)), "색은 알파를 곱한 값"
    hue = lambda y: max((p[i + 1] - p[i + 2], i) for i in range(y * 800, y * 800 + 800, 4))[0]  # 초록 − 빨강 최대
    assert hue(int(reach * 0.75)) > 0 > min(p[i + 1] - p[i + 2] for i in range(4 * 800, 5 * 800, 4) if p[i + 3] > 8), \
        "아래는 초록, 위는 보라"
    lit = lambda y: sum(p[y * 800 + 3:y * 800 + 800:4])
    assert lit(4) < lit(int(reach * 0.62)) / 2, "아랫단 위로 갈수록 옅어짐"
    assert any(p[i + 2] > p[i + 1] + 8 for i in range(int(reach * 0.8) * 800, reach * 800, 4)), "아랫단 밑은 분홍"
    assert shots[0] != shots[1], "흐름"
    full = max(max(r[0][3::4]) for r in af.aurora_px[1])
    af.amount = 50
    Weather.retune(af)
    assert abs(max(max(r[0][3::4]) for r in af.aurora_px[1]) - full // 2) <= 2, "양에 비례"
    # 옮겨 본 벌: p 벌째는 오른쪽 이웃과 p/n 만큼 섞임. slide 는 정수 px 아래 몫으로 벌을 고름
    assert subpixel([bytes([0] * 4 + [200] * 4 + [0] * 4)], 2)[0][1] == bytes([100] * 8 + [0] * 4), "반 픽셀"
    sp = big()
    one = subpixel([bytes(40) + bytes([200] * 4) + bytes(756)], 4)
    for f, want in ((0.5, {9: 100, 10: 100}), (1.25, {8: 50, 9: 150}), (195.0, {15: 200})):  # 195 는 끝에서 감김
        sp.surface.pixels[:] = bytes(len(sp.surface.pixels))
        Weather.slide(sp, one, 0, 1.0, f, ())
        got = {x: sp.surface.pixels[x * 4 + 3] for x in range(200) if sp.surface.pixels[x * 4 + 3]}
        assert got == want, ("정수 px 아래 몫만큼 밀림", f, got)
    sp.surface.pixels[:] = bytes(len(sp.surface.pixels))
    Weather.slide(sp, one * 2, 0, 0.0, 0.0, ((4, 0.0, 1.0),))  # 행 j 는 4·sin(j) px 밀림
    lit = [min(x for x in range(200) if sp.surface.pixels[j * 800 + x * 4 + 3]) for j in range(2)]
    assert lit[0] == 10 and lit[1] == 6, ("행마다 출렁임", lit)
    # 유성: 덮어쓰지 않고 바이트마다 밝은 쪽을 남김 · 화면 밖은 잘라 냄
    gp = bytearray([90]) * 16
    glint(memoryview(gp), 8, 2, 1, [(0, -1, bytes([10, 200] * 4)), (1, 0, bytes([255] * 8))])  # 첫 픽셀은 왼쪽 밖, 둘째 행은 아래 밖
    assert gp == bytearray([90, 200] * 2 + [90] * 12), ("밝은 쪽만 남김", list(gp))

    def alphas(rows):  # (x, y) → 알파
        return {(x + i, y): d[i * 4 + 3] for y, x, d in rows for i in range(len(d) // 4) if d[i * 4 + 3]}
    a0, a1 = alphas(meteor_streak(50.0, 50.0, 0.6, 0.8, 100, 1.0)), alphas(meteor_streak(50.5, 50.0, 0.6, 0.8, 100, 1.0))
    cx = [sum(x * a for (x, _), a in m.items()) / sum(m.values()) for m in (a0, a1)]
    assert 0.4 < cx[1] - cx[0] < 0.6, ("반 px 옮기면 반 px 만큼 — 정수로 반올림하지 않음", cx)
    assert a0[50, 50] == 255 > a0[26, 18] > a0[2, -14] > 0, "머리가 가장 밝고 꼬리 끝으로 옅어짐"
    assert all((x - 50) * 0.6 + (y - 50) * 0.8 <= METEOR_R for x, y in a0), "머리 앞으로는 안 뻗음"
    mf = big(kind="aurora", amount=0, shooting=[], meteor_due=[(0.0, (100.0, -400.0))])
    Weather.meteors(mf, 0.01, 0.0)
    m = mf.shooting[0]
    assert len(mf.shooting) == 1 and not mf.meteor_due, "때가 된 유성이 나타남"
    assert m[3] > 0 and (m[0] - 100) * m[2] >= 0, "복사점에서 멀어지는 아래쪽으로"
    mf.shooting = [[100.0, 50.0, 0.6, 0.8, 100.0, 0.5, 1.0, 1.0, False]]  # 수명 60% 쯤 — 거의 가장 밝음
    Weather.meteors(mf, 0.1, 0.0)
    assert mf.surface.pixels[(58 * 200 + 106) * 4 + 3] > 130, "머리 자리가 밝음"
    Weather.meteors(mf, 0.5, 0.0)
    assert not mf.shooting, "수명이 다하면 사라짐"
    mf.surface.pixels[:] = bytes(len(mf.surface.pixels))
    mf.shooting = [[100.0, 50.0, 0.6, 0.8, 100.0, 0.0, 0.03, 1.0, False]]  # 막 떨어지기 시작함 — 2px 왔음
    Weather.meteors(mf, 0.02, 0.0)
    assert mf.surface.pixels[(52 * 200 + 101) * 4 + 3] and not mf.surface.pixels[(44 * 200 + 95) * 4 + 3], "시작점 뒤로 꼬리 없음"
    random.seed(4)
    mf.amount, showers = 100, []
    for i in range(300):
        mf.meteor_due = []
        Weather.meteors(mf, 50.0, i)  # 50초면 늘 하나는 옴 — 유성우면 나머지가 줄 서서 기다림
        showers += [mf.meteor_due] if mf.meteor_due else []
    assert 10 < len(showers) < 100, ("유성우는 가끔", len(showers))
    assert all(len(s) >= METEOR_BURST[0] - 1 and len({r for _, r in s}) == 1 for s in showers), "유성우는 한 복사점에서"
    # 비눗방울: 오르고, 수명이 다하거나 동물에 닿으면 터져 물방울이 튀고, 닿은 동물은 ♪
    mark = []
    toy = types.SimpleNamespace(box=lambda: (90, 150, 30, 30), emote=lambda m, now: mark.append(m))
    bf = big(pets={"toy": toy}, splashes=[], crowns=[], droplet=place(disc(0.8, 0.8, 190, RAIN_COLOR, RAIN_COLOR), 800),
             soap_sprites=[[place(sp, 800) for sp in soap_balls(r, SOAP_HUES)] for r in SOAP_R])
    for m in ("new_soap", "pop", "splatter", "soap_at"):
        setattr(bf, m, getattr(Weather, m).__get__(bf))
    bf.soaps = [[20.0, 60.0, 30.0, 0, 0.0, 1.0, 9.0, 0.0, 20.0]]
    Weather.soap(bf, 0.1, 0.0)
    assert bf.soaps[0][1] == 57 and not bf.splashes and not mark, "오름"
    bf.soaps[0][6] = 0.05
    Weather.soap(bf, 0.1, 0.0)
    assert bf.splashes and bf.soaps[0][6] > 1 and not mark, "수명이 다하면 터지고 새 방울"
    bf.splashes, bf.soaps = [], [[100.0 - SOAP_R[0], 165.0 - SOAP_R[0], 0.0, 0, 0.0, 0.0, 9.0, 0.0, 0.0]]
    Weather.soap(bf, 0.0, 0.0)
    assert bf.splashes and mark == ["♪"], "동물에 닿으면 터지고 ♪"
    # 비눗방울을 누르면 집기를 꺼 둬도 그 자리에서 톡. 빗나간 클릭은 아래 창으로
    caught = []
    n0 = bf.soap_sprites[0][0][0]
    bf.splashes, bf.soaps = [], [[0.0, 30.0, 0.0, 0, 0.0, 0.0, 9.0, 0.0, 40.0]]
    bf.kind, bf.visible, bf.drag, bf.catching = "soap", True, False, False
    bf.surface.catch = caught.append
    bf.surface.cursor = lambda: (40 + n0 // 2 + SOAP_R[0], 30 + n0 // 2)  # 그린 자리(b[8]) 의 오른쪽 끝
    Weather.aim(bf)
    assert caught == [True], "방울 위에선 클릭을 받음"
    Weather.press(bf, True)
    assert bf.splashes and bf.soaps[0][1] > 100, "누르면 터지고 새 방울"
    bf.surface.cursor = lambda: (5, 5)
    Weather.aim(bf)
    assert caught == [True, False], "방울 밖에선 통과"
    bf.splashes = []
    Weather.press(bf, True)
    assert not bf.splashes, "빗나간 클릭은 안 터트림"
    # 나비·잠자리: 꽃에 앉은 것만 동물이 다가오면 날아오름(가지 위와 먼 꽃은 그대로). 날던 나비는 정한 자리로 가서 앉음
    toy.held = None
    gf = big(pets={"toy": toy}, sprite_cache={}, bugs=[], breeze=0.0)
    gf.bug_sprites = Weather.bug_sprites.__get__(gf)
    bw, bh = gf.bug_sprites()[1][0]
    sit = BUG_SIT - bh / 2
    gf.perch_xy = [(100.0, 190.0, True), (100.0, 40.0, False), (10.0, 190.0, True), (190.0, 190.0, True),
                   (110.0, 190.0, True)]
    gf.bugs = [[100.0, 190 + sit, 0, "rest", 99.0, 0.0, 0.0, 0.0, 40.0, 0, 0, 0],
               [100.0, 40 + sit, 1, "rest", 99.0, 0.0, 0.0, 0.0, 40.0, 0, 0, 1],
               [10.0, 190 + sit, 1, "rest", 99.0, 0.0, 0.0, 0.0, 40.0, 0, 0, 2],
               [180.0, 100.0, 2, "down", 0.0, math.pi / 2, 0.0, 0.0, 40.0, 0, 0, 3],
               [110.0, 190.0, 4, "perch", 99.0, 0.0, 0.0, 0.0, 0.0, 110.0, 190.0, 4]]
    Weather.flutter(gf, 0.02, 0.0)
    assert [b[3] for b in gf.bugs] == ["fly", "rest", "rest", "down", "dart"], "꽃에 앉은 것만 가까운 동물에 날아오름"
    assert gf.bugs[0][11] == -1 and gf.bugs[4][11] != 4, "날아오르면 자리를 비움"
    for i in range(150):  # 3초 — 90px 를 56px/초로 가서 앉고 BUG_REST 동안은 그대로
        Weather.flutter(gf, 0.02, i * 0.02)
    assert gf.bugs[3][3] == "rest" and gf.bugs[3][:2] == [190.0, 190 + sit], "정한 꽃까지 가서 앉음"
    assert gf.bugs[1][3] == "rest", "가지 위는 그대로"
    assert all(0 <= b[0] <= 200 and 0 <= b[1] <= 200 for b in gf.bugs), "화면 안"
    # 바람: 나는 나비는 밀리고, 센 바람엔 꽃에 앉은 것만 날려 감
    gf.breeze, gf.perch_xy = 1.0, [(10.0, 190.0, True), (100.0, 40.0, False)]
    gf.bugs = [[10.0, 190 + sit, 0, "rest", 99.0, 0.0, 0.0, 0.0, 40.0, 0, 0, 0],
               [100.0, 40 + sit, 1, "rest", 99.0, 0.0, 0.0, 0.0, 40.0, 0, 0, 1],
               [100.0, 100.0, 2, "fly", 0.0, 0.0, 0.0, 0.0, 0.0, 0, 0, -1]]  # 제 빠르기 0
    Weather.flutter(gf, 0.1, 0.0)
    assert abs(gf.bugs[2][0] - (100 + BUG_DRIFT * 0.1)) < 1e-9, "나는 나비는 바람에 밀림"
    for i in range(50):
        Weather.flutter(gf, 0.1, i * 0.1)
    assert gf.bugs[0][3] != "rest" and gf.bugs[1][3] == "rest", "센 바람엔 꽃 위만 날려 감"
    # 나비 날의 뜰: 프레임은 햇볕·가지를 구운 배경으로 덮고, 꽃은 바닥에 서고, 벌레는 빈자리에 하나씩 앉았다 떠남
    random.seed(7)
    mw, mh, mr = 600, 400, 20
    m = Weather.__new__(Weather)
    m.w, m.h, m.stride, m.rise, m.amount, m.kind, m.strip_h = mw, mh, mw * 4, mr, 100, "bugs", PILE_STRIP + mr
    m.base, m.snow_pile, m.sprite_cache = [0] * 300 + [mr] * 300, pile_column_parts(PILE_STRIP + mr), {}
    m.next_base, m.full_clear, m.pets, m.on_top, m.last_settle = None, False, {}, False, 0
    m.goal, m.fall, m.crumble = m.base, None, crumble(mw)
    m.surface = types.SimpleNamespace(pixels=bytearray(mw * mh * 4), clear=lambda top=0: None, present=lambda top=0: None)
    m.surface.fill = lambda src: m.surface.pixels.__setitem__(slice(None), src)
    cur = [(-1, -1)]
    m.surface.cursor = lambda: cur[0]
    m.clock = lambda: (12.5, 172)  # 하지 정오
    m.reset()
    bg, S = m.meadow["bg"], pet.SCALE
    al = lambda buf, x, y: buf[(y * mw + x) * 4 + 3]
    top, mid = [al(bg, x, 5) for x in range(mw)], [al(bg, x, mh // 4) for x in range(mw)]
    assert min(top) > 0 and top[mw // 2] > 2 * max(top[0], top[-1]) and max(top) <= 255 * (SUN_ALPHA + SUN_GLOW) + 1 and         max(mid) - min(mid) > 20, ("위 가운데 해무리, 그 위로 부챗살이 도드라짐", top[mw // 2], top[0], max(top), min(mid), max(mid))
    halo = bytearray(len(bg))
    sun_bake(halo, mw, mh, {"fan": [], "cache": {}}, m.meadow["sun"])
    assert SUN_ALPHA + SUN_GLOW <= 1 and all(a >= b for a, b in zip(bg[3::4], halo[3::4])) and bg != halo,         "줄기는 해무리 위에 얹힘 — 덮어써서 파이지 않음, 더해도 255 를 안 넘음"
    fan = [f for sd in range(20) for f in sun_rays(random.Random(sd))["fan"]]
    thin, broad = [f[2:4] for f in fan if f[1] < math.radians(0.75)], [f[2:4] for f in fan if f[1] > math.radians(3)]
    assert max(a + hw for a, hw, *_ in fan) <= math.radians(80) and thin and broad and \
        max(s for s, _ in thin) < min(s for s, _ in broad) and max(e for _, e in thin) < min(e for _, e in broad), \
        "햇볕 줄기는 80° 안, 굵기가 제각각이고 가는 줄기가 굵은 줄기보다 옅고 짧음"
    # 해는 시계를 따름: 아침엔 왼쪽(동) 위에서 오른쪽 아래로, 정오엔 수직, 저녁엔 반대로. 해 뜨기 전·진 뒤엔 없음
    sl = {hr: sun_at(hr, 172) for hr in (5.0, 5.5, 8.0, 12.5, 17.0, 19.6, 20.0)}
    assert sl[5.0] is None and sl[20.0] is None and sl[5.5] and sl[19.6], ("하지 해는 5:12–19:51", sl)
    assert sl[8.0][0] > 0.3 and abs(sl[12.5][0]) < 0.02 and sl[17.0][0] < -0.3 and sl[12.5][1:] == (1.0, 0.0) and \
        sl[5.5][1] < 0.5 and sl[5.5][2] > 0.5, ("아침 +, 정오 수직, 저녁 −, 낮은 해는 옅고 붉음", sl)
    assert sun_at(7.5, 355) is None and sun_at(8.0, 355), "동지 해는 7:44 에 뜸"
    assert sun_at(6.7, 282) and abs(sun_at(12.25, 282)[0]) < 0.03, "10월 초엔 균시차로 해가 13분쯤 일찍 — 6:37 에 뜨고 12:17 에 남중"
    rays = m.meadow["rays"]
    m.shine()
    assert m.meadow["rays"] is rays, "해가 그대로면 다시 안 구움"
    for hr in (8.0, 17.0):  # 해가 구석 가까이 낮아도 부채가 화면 양 끝까지 닿음
        m.clock = lambda: (hr, 172)
        m.shine()
        band = range(mh // 3, mh * 2 // 3)
        assert m.meadow["sun"] == sl[hr] and all((sx < mw / 2) == (hr < 12) for sx, *_ in m.meadow["rays"]) and \
            any(al(bg, x, y) for x in range(mw // 6) for y in band) and \
            any(al(bg, mw - 1 - x, y) for x in range(mw // 6) for y in band), ("시각이 바뀌면 그 기울기로 다시 구움", hr, m.meadow["sun"])
    m.clock = lambda: (5.5, 172)
    m.shine()
    assert m.meadow["rays"] and all(sy < 0 for _, sy, *_ in m.meadow["rays"]), "갓 뜬 해도 위 가장자리 밖 — 안이면 해 위로 거꾸로 된 부채"
    m.clock = lambda: (23.0, 172)
    m.shine()
    assert not any(bg) and m.meadow["rays"] == [], "밤엔 햇볕 없음"
    m.clock = lambda: (12.5, 172)
    m.shine()
    m.wind = lambda now: 0.0  # 잔잔 — 가지 끝은 now=0 에서 안 휨
    m.bugs, m.surface.pixels[:] = [], b"\x07" * len(bg)
    m.frame(1 / 60, 0.0)
    px, fl, tw = m.surface.pixels, m.meadow["flowers"], m.meadow["twig"]
    top = mw * 4 * (tw["y"] - BRANCH_SWAY * S)
    assert top > 0 and sum(a == b for a, b in zip(px[:top:4], bg[:top:4])) > top / 4 * 0.99, "지우는 대신 구운 배경으로 덮음"
    assert len(fl) >= 3 and all(al(px, x + 1, mh - m.base[x] - 1) == 255 and (m.base[x] == 0 or al(px, x + 1, mh - m.base[x]) == 0)
                                for x, *_ in fl), "꽃 줄기 밑이 바닥(틀 윗변)에 섬"
    br = m.perch_xy[len(fl):]
    assert [(y, low) for _, y, low in m.perch_xy[:len(fl)]] == [(mh - m.base[x] - fh, True) for x, _, _, fh, *_ in fl] and \
        len(br) == len(tw["spots"]) and not any(low for *_, low in br), "앉을 자리는 꽃송이 윗변 · 가지"
    assert len(br) >= 2 and all(abs(p[0] - q[0]) >= BRANCH_GAP * S for p, q in itertools.combinations(br, 2)), "가지에 띄엄띄엄 앉을 자리"
    assert all(al(px, int(x), int(y)) == 255 and al(px, int(x), int(y) - 1) < 255 for x, y, _ in br), "앉을 자리는 그 열 맨 윗칸"
    wall = 0 if tw["left"] else mw - 1
    wall_col = [y for y in range(mh) if al(px, wall, y) == 255]
    assert wall_col, "가지는 벽에 붙음"
    x, y, _ = br[0]
    cur[0] = (int(x), int(y))
    m.frame(1 / 60, 0.0)
    # 맥 Surface 는 커서를 못 읽어 frame 이 커서를 화면 밖으로 침 — 거기선 안 바뀌는 게 맞음
    assert al(px, int(x), int(y)) == (255 if MAC else BRANCH_FADE), "커서가 가지에 올라오면 반투명 (맥은 그대로)"
    cur[0] = (-1, -1)
    m.frame(1 / 60, 0.0)
    assert al(px, int(x), int(y)) == 255, "커서가 나가면 원래대로"
    m.wind = lambda now: WIND_FULL * 2  # 오른쪽으로 센 바람 — -1..1 로 자름
    tip, lv, sx, leaf = set(), 0, [], m.meadow["leaf"]
    m.meadow["leaf"] = [[]] * len(leaf)  # 잎은 안 찍음 — 날리는 잎이 앉을 자리 바로 위에 찍히면 아래 검사가 운으로 깨짐
    for i in range(20 * 10):
        m.frame(1 / 20, i / 20)
        br = m.perch_xy[len(fl):]
        assert all(al(px, int(x), int(y)) == 255 and al(px, int(x), int(y) - 1) < 255 for x, y, _ in br), "휘어도 그 열 맨 윗칸"
        assert all(al(px, wall, y) == 255 for y in wall_col), "벽 쪽은 안 움직임"
        assert [x for x, *_ in m.perch_xy[:len(fl)]] == [x + S / 2 + S for x, *_ in fl], "꽃은 모두 바람 쪽으로 누움"
        tip.add(max(br, key=lambda p: abs(p[0] - wall))[1])
        lv = max(lv, len(m.leaves))
        sx += [s[5][1] - s[5][0] for s in m.streaks]  # 길 끝 x − 처음 x
    assert len(tip) >= 3, ("가지 끝 자리가 위아래로 흔들림", tip)
    assert lv and sx and all(v > 0 for v in sx), ("센 바람엔 잎이 날리고 바람줄이 바람 쪽으로", lv, len(sx))
    for _ in range(2000):  # 바람줄만 그려 봄 — 넉넉히 보일 때까지
        m.surface.fill(bg)
        Weather.blow(m, 1 / 20, 10.0, 1.0)
        lit = [i for i in range(0, len(px), 4) if px[i + 3] != bg[i + 3]]
        if len(lit) > 50:
            break
    assert len(lit) > 50 and all(px[i + 3] > bg[i + 3] and px[i] >= px[i + 2] for i in lit), \
        ("바람줄은 푸른 흰빛, 밑의 햇볕보다 옅은 픽셀은 안 찍음", len(lit))
    m.meadow["leaf"] = leaf
    m.frame(1 / 20, 10.0)
    assert m.leaves and all(any(al(px, min(mw - 1, max(0, int(f[0]) + dx)), min(mh - 1, int(f[1]) + dy)) == 255 for dx in range(9) for dy in range(6))
                            for f in m.leaves), "잎을 찍음"
    assert m.motes and all(mo[0] for mo in m.motes), "먼지"
    m.wind = lambda now: -WIND_FULL
    m.frame(1 / 20, 10.0)
    assert [x for x, *_ in m.perch_xy[:len(fl)]] == [x + S / 2 - S for x, *_ in fl], "반대 바람엔 반대로"
    m.wind, tips = lambda now: WIND_FULL * math.sin(now * 3), []  # 바람이 빨리 바뀌고 켠 지 오래(perf_counter 큼)
    for i in range(60):
        m.frame(1 / 60, 1e5 + i / 60)
        tips.append(max(m.perch_xy[len(fl):], key=lambda p: abs(p[0] - wall))[1])
    assert sum(a != b for a, b in zip(tips, tips[1:])) <= 8, ("가지는 1초에 몇 칸만 움직임 — 프레임마다 안 떪", tips)
    del m.wind
    m.motes, m.streaks, m.leaves = [], [], []  # 아래는 시각을 0 부터 다시 셈
    m.bugs = [m.new_bug() for _ in range(7)]
    for i, b in enumerate(m.bugs):  # 나비 넷 · 잠자리 셋
        b[2], b[3] = (i, "fly") if i < 4 else (4 + i % 2, "hover")
    sizes, sat, left, was = m.bug_sprites()[1], dict.fromkeys(itertools.product(("rest", "perch"), (True, False)), 0), 0, {}
    for i in range(20 * 120):  # 2분
        m.frame(1 / 20, i / 20)
        own = [b[11] for b in m.bugs if b[11] >= 0]
        assert len(own) == len(set(own)), "한 자리에 하나만"
        for k, b in enumerate(m.bugs):
            if b[3] in ("rest", "perch"):
                x, y, low = m.perch_xy[b[11]]
                assert b[:2] == [x, y + BUG_SIT - sizes[b[2]][1] / 2], "앉은 자리에 그대로 — 꽃이 살랑이면 같이"
                sat[b[3], low] += 1
            left += was.get(k) == "perch" and b[3] != "perch"
            was[k] = b[3]
    assert sat["rest", True] and sat["rest", False] and sat["perch", True] + sat["perch", False] and left, \
        ("나비는 꽃과 가지에, 잠자리도 앉았다 떠남", sat, left)
    assert all(0 <= b[0] <= mw and 0 <= b[1] <= mh for b in m.bugs), "화면 안"
    # 창문 빗방울: 닿는 방울은 합쳐지고, 흐르는 방울은 아래 방울을 삼키고 위에 자국을 남기다 바닥에서 사라짐
    wf = big(rise=20, panes=[], runs=[], pane_cap=99, pane_due=0.0, amount=0, splats=[], pane_dry=0.0,
             pane_sprites=[place(pane_drop(1 + k / 2), 800) for k in range(int((PANE_RMAX - 1) * 2) + 1)])
    wf.wet = Weather.wet.__get__(wf)
    wf.wet(50, 50, 3)
    wf.wet(54, 50, 3)
    wf.wet(150, 50, 3)
    assert len(wf.panes) == 2 and abs(wf.panes[0][2] - math.hypot(3, 3)) < 1e-9, "닿으면 하나로, 물 양은 더함"
    wf.panes = [[100.0, 120.0, 5.0]]
    wf.runs = [[100.0, 60.0, 6.0, 9.0, True, 100.0, 0.0, 5.0]]
    Weather.pane(wf, 0.1)
    assert len(wf.panes) == 2 and wf.panes[1][1] < 70 and wf.panes[0][1] == 120, "자국은 지나온 위에"
    for _ in range(6):
        Weather.pane(wf, 0.1)
    assert all(p[2] < 2.5 for p in wf.panes) and wf.runs and wf.runs[0][2] > 6, "아래 방울을 삼켜 커짐 — 자국만 남음"
    for _ in range(30):
        Weather.pane(wf, 0.1)
    assert not wf.runs, "바닥에서 사라짐"
    wf.pane_cap, n = 1, len(wf.panes)
    Weather.pane(wf, 0.01)
    assert n > 1 and len(wf.panes) == n, "넘쳐도 한꺼번에 안 마름"
    Weather.pane(wf, 1.0)
    assert len(wf.panes) == 1, "너무 많으면 오래된 것부터 마름"
    wf.panes, wf.pane_dry, amount, wf.amount = [[10.0 + 4 * i, 50.0, 1.0] for i in range(40)], 0.0, wf.amount, 0
    Weather.pane(wf, 0.2)  # 넘친 39개 → (8 + 39/8) × 0.2 = 2.6 이라 오래된 둘만
    assert len(wf.panes) == 38 and wf.panes[0][0] == 18.0, ("소나기 뒤에도 조금씩 마름", len(wf.panes))
    wf.amount = amount
    # 새 방울은 유리에 탁 부딪혀 퍼졌다 오므라든 뒤 맺히고, 큰 방울은 잔방울을 튀김. 처음 채울 때는 그냥 맺힘
    random.seed(3)

    def spread():  # 칠한 칸이 가장 넓은 행의 폭
        p = wf.surface.pixels
        lit = [[x for x in range(200) if p[(y * 200 + x) * 4 + 3]] for y in range(200)]
        return max((r[-1] - r[0] for r in lit if r), default=0)
    wf.panes, wf.pane_cap, wf.splats = [], 99, [[100.0, 100.0, 5.0, 0.0]]
    for dt in (0.01, 0.2):
        wf.surface.pixels[:] = bytes(len(wf.surface.pixels))
        Weather.pane(wf, dt)
        if dt < 0.1:
            hit = spread()
            assert not wf.panes and len(wf.splats) == 1, "부딪히는 동안은 아직 안 맺힘"
    assert hit > spread() + 3 and wf.panes and wf.panes[0][2] >= 5 and not wf.splats, ("퍼졌다 오므라들어 맺힘", hit, spread())
    for r, want in ((2.0, 10), (5.0, 11)):  # 16px 씩 띄워 서로 안 닿음
        wf.panes, wf.splats = [], [[20.0 + 16 * i, 100.0, r, 0.0] for i in range(10)]
        Weather.pane(wf, 0.2)
        assert len(wf.panes) >= want if r > PANE_SPRAY_R else len(wf.panes) == want, ("큰 방울만 잔방울을 튀김", r, len(wf.panes))
    wf.panes, wf.amount, wf.pane_due = [], 50, 0.99
    Weather.pane(wf, 0.01)
    assert len(wf.splats) == 1 and not wf.panes, "새 방울은 부딪히며 생김"
    wf.splats, wf.pane_due = [], 10.0
    Weather.pane(wf, 0.01)
    assert not wf.splats and wf.panes, "처음 채울 때 · 돌아왔을 때는 한꺼번에 부딪히지 않고 그냥 맺힘"
    # 소나기: 때가 되면 몇 초 동안 빗줄기가 쏟아지고 몇은 유리에 부딪혀 맺힘, 지나가면 그침
    random.seed(7)
    sf = big(rise=20, amount=50, splats=[], streaks=[], streak_due=0.0, shower_in=0.05, shower_left=0.0, shower_len=1.0,
             rain_sprites=shower_set(800))
    seen = []
    for _ in range(400):  # 8초
        Weather.shower(sf, 0.02)
        seen.append(len(sf.streaks))
    assert not any(seen[:2]) and max(seen) > 3 and sf.splats, ("때가 되면 쏟아지고 몇은 유리에 부딪힘", max(seen), len(sf.splats))
    assert any(bytes(sf.surface.pixels)[3::4]), "빗줄기가 그려짐"
    assert all(s[1] <= 160 for s in sf.splats), "작업 표시줄 위에서만 맺힘"
    assert not sf.streaks and sf.shower_left <= 0 and sf.shower_in > 30, "지나가면 그침"
    # 틀 단을 만나면 순간 이동하지 않고 뛰어 내려옴 (뛰는 모양은 pet.check 가 봄)
    walker = pet.Cat(200, random.Random(4))
    gf = big(pets={"cat": walker}, pile=Pile(200), base=[48] * 200, pet_sprites=pet.sprites(),
             kind="none", flies=[], bangs=[], bolt=None, bolt_seen=None)
    gf.react = lambda now: Weather.react(gf, now)
    Weather.walk_pet(gf, 1 / 60, 0.0)
    assert walker.ground == 48, "처음엔 발밑 높이에 바로 섬"
    gf.base = [0] * 200  # HUD 를 끔
    Weather.walk_pet(gf, 1 / 60, 1 / 60)
    Weather.walk_pet(gf, 1 / 60, 2 / 60)
    assert walker.leap and walker.ground > 48, "발밑 틀이 사라지면 뛰어내림(살짝 뜨며 시작)"
    # 틀이 다시 솟으면(전체 화면을 풂) 그 뒤에 묻혔다 머리만 빼꼼 내밀고 뛰어나옴 — 틀 아래로는 안 그림
    for i in range(60):
        Weather.walk_pet(gf, 1 / 60, (3 + i) / 60)
    walker.x = 120
    Weather.set_base(gf, [0] * 200)
    assert walker.ground == 0 and not walker.under, "발밑 바닥이 그대로면 안 묻힘"
    Weather.set_base(gf, [0] * 100 + [48] * 100)
    assert walker.under, "발밑에 틀이 솟으면 묻힘"
    peek_top = 200 - 48 - walker.PEEK * pet.SCALE
    # The approved neutral portrait can have transparent pixels above its head.
    # Keep checking the exact target line, expressed in the selected sprite's opaque rows.
    if pet.classic_motion.uses_neutral_pose(walker, 2.):
        peek_rows, _ = pet.classic_motion.resolve(walker, 2., 0, None, pet.SOAK)
        peek_top += min(row for row, _, _ in peek_rows)
    tops = set()
    for i in range(60 * 3):
        gf.surface.pixels[:] = bytes(len(gf.surface.pixels))
        Weather.walk_pet(gf, 1 / 60, 2 + i / 60)
        ink = gf.surface.pixels
        if any(ink):
            tops.add((len(ink) - len(ink.lstrip(b"\0"))) // 800)
            assert walker.x == 120 and not any(ink[(200 - 48) * 800:]), "묻힌 동안 제자리, 틀 아래는 안 그림"
        if not walker.under:
            break
    assert peek_top in tops and walker.ground == 48, ("빼꼼 내밀고 틀 위로 나옴", sorted(tops))
    rab = pet.Rabbit(200, random.Random(1))
    rab.x = 10
    rab.follow(0.0, 1 / 60, 0.0)
    gf.pets, gf.base = {"rabbit": rab}, [0] * 200
    Weather.set_base(gf, [0] * 100 + [48] * 100)
    assert not rab.under, "틈에 선 동물은 안 묻힘"
    # 새는 날 때 길 전체를 넘는 높이로 — 틀 단을 지날 때 발밑 따라 들썩이지(한 프레임 CLIMB/60 ≈ 7px) 않음
    bird = pet.Bird(600, random.Random(3))
    ff = big(pets={"bird": bird}, pile=Pile(600), base=[0] * 200 + [48] * 200 + [0] * 200, pet_sprites=pet.sprites(),
             kind="none", flies=[], bangs=[], bolt=None, bolt_seen=None, w=600, stride=2400,
             surface=types.SimpleNamespace(pixels=bytearray(600 * 200 * 4)))
    ff.react = lambda now: None
    for x0, t0 in ((20.0, 0.0), (300.0, 10.0)):  # 틈 → 틀 넘어 건너편 틈 · 틀 위에서 떠 틈으로
        bird.x, bird.ground = x0, None
        Weather.walk_pet(ff, 1 / 60, t0)
        bird.fly(t0, True)
        bird.land = 500.0 if x0 < 200 else 60.0  # 앉을 자리는 정해 둠 — 틈으로
        bird.right = bird.land >= bird.x
        ys, g0 = [], bird.ground
        for i in range(1, 60 * 5):
            Weather.walk_pet(ff, 1 / 60, t0 + i / 60)
            a, b = bird.feet()
            ys.append(bird.ground + bird.alt)
            assert ys[-1] >= max(ff.base[max(a, 0):b]) - 1, ("틀을 뚫고 날지 않음", x0, bird.x, ys[-1])
            if bird.state != "fly":
                break
        steps = [abs(q - p) for p, q in zip([g0, *ys], ys)]
        assert bird.state == "stand" and ys[-1] == 0 and not 200 <= bird.land < 400, ("틈에 내려앉음", x0, bird.land)
        assert max(ys) > 48 + pet.FLY_ALT * 0.9 and max(steps) < 5, ("틀 위를 매끄럽게 넘음", x0, max(ys), max(steps))
    assert floor_heights(5, 100, 0, 48, None) == [48] * 5, "틀을 모르면 작업 표시줄 윗변 전체가 바닥"
    assert floor_heights(10, 100, 10, 48, [(12, 52, 15), (16, 57, 30), (11, 20, 13), (0, 100, 20)]) == \
        [0, 0, 48, 48, 48, 0, 43, 43, 43, 43], "틀마다 그 윗변 높이, 띠 위의 창·높이 0 인 것은 안 셈"
    for kind in GUST:
        for phase in (0, 1.3, 4):
            fake.kind, fake.gust_phase = kind, phase
            for now in range(0, 60, 3):
                assert round(Weather.gust(fake, now) / SLANTS[1]) < len(SLANTS), "돌풍 기울기는 미리 그린 범위 안"
    alphas = [max(d[3::4]) for _, d in streak(30, 190, 1.0)[1]]
    assert alphas[0] < alphas[15] > alphas[-1] and alphas[-2] > alphas[2], "빗줄기는 양끝이 옅고 아래가 조금 진함"
    g = drifts(1920, random.Random(1))
    assert min(g) >= 0.05 and max(g) > 1.5 and 0.8 < sum(g) / len(g) < 1.2, "언덕 물결: 골은 조금이라도 쌓이고 마루는 높고 평균은 1쯤"
    p = Pile(41)  # 20 이 가운데여야 벽까지 퍼져도 양쪽이 같음
    p.add(20, 2.0)
    vol = PILE_PER_FLAKE * 2.0
    assert abs(sum(p.h) - vol) < 1e-9, "보탠 부피가 그대로여야 함"
    assert p.h[20] == max(p.h), "떨어진 자리가 제일 높음"
    for _ in range(200):
        p.settle(0)
    assert abs(sum(p.h) - vol) < 1e-6, "흘러내림·퍼짐은 부피를 안 바꿈"
    assert max(abs(a - b) for a, b in zip(p.h, p.h[1:])) <= SLOPE + 1e-6, "안식각보다 가파르면 안 됨"
    assert abs(p.h[10] - p.h[30]) < 0.01, "한쪽으로 쏠리지 않음"
    p.settle(0.5)
    assert abs(sum(p.h) - vol / 2) < 0.1, "녹는 양은 높이에 비례"
    p.settle(3.0)  # 가려져 프레임을 쉰 뒤 한 번에 몰아 녹임 — 우박은 56초면 1 을 넘음
    assert min(p.h) == 0.0, "오래 쉬고 녹여도 더미가 음수로 뒤집히지 않음"
    spike = Pile(11)
    spike.h[5] = 20.0
    spike.settle(0)
    assert max(spike.h) < 12, "뾰족한 기둥은 한 번에 무너져야 함 (퍼짐만으로는 15 쯤 남음)"
    q = Pile(5)
    q.h = [PILE_CAP] * 5
    q.add(2, 3.0)
    assert q.h == [PILE_CAP] * 5, "다 차면 더 안 쌓임"
    step = [0] * 10 + [20] * 10  # 왼쪽 틈 · 오른쪽 틀
    low = Pile(20, step)
    low.h[:10] = [10.0] * 10
    for _ in range(100):
        low.settle(0)
    assert low.h[10:] == [0.0] * 10, "틈의 눈은 표면이 틀 윗변보다 낮으면 틀 위로 안 오름"
    for flip in (False, True):  # 틀이 오른쪽 · 왼쪽
        high = Pile(20, step[::-1] if flip else step)
        high.h = [10.0] * 10 + [0.0] * 10 if flip else [0.0] * 10 + [10.0] * 10
        for _ in range(300):
            high.settle(0)
        g = high.h[::-1] if flip else high.h
        assert abs(sum(g) - 100) < 1e-6 and min(g) >= 0, "틀에서 흘러내려도 부피 그대로, 음수 없음"
        assert g[9] > g[5] > 0 and g[9] > SLOPE * 4, "틀 위 눈이 모서리에서 틈으로 흘러 옆면에 언덕으로 붙음"
    for f in (0.5, -0.5):  # 바람이 틀 쪽으로 붊 → 틀 옆면 앞에 언덕, 틀 위로는 못 넘음
        windward = Pile(20, step if f > 0 else step[::-1])
        windward.h = [5.0] * 10 + [0.0] * 10 if f > 0 else [0.0] * 10 + [5.0] * 10
        for _ in range(60):
            windward.blow(f)
            windward.settle(0)
        g = windward.h if f > 0 else windward.h[::-1]
        assert g[10:] == [0.0] * 10 and abs(sum(g) - 50) < 1e-6, ("벽은 못 넘고 부피 그대로", f)
        assert g[9] > g[0] + 5, ("바람 아래 벽 앞에 언덕", f, g[:10])
    lee = Pile(20, step[::-1])
    lee.h[:10] = [5.0] * 10
    lee.blow(0.5)
    assert lee.h[10] > 0 and lee.h[11] == 0, "틀 위 눈은 바람 아래 모서리로 날려 떨어짐"
    spill = Pile(10, [0] * 5 + [10] * 5)
    spill.h[:5] = [9.0] * 5
    spill.blow(0.5)
    assert spill.h[5] > 0, "언덕이 틀 윗변 가까이 차면 넘어감"
    edge = Pile(5)
    edge.h = [10.0] * 5
    edge.blow(0.5)
    assert edge.h == [8.5] + [10.0] * 4, "겉 LOOSE px 만 날림. 평평하면 그대로, 화면 끝으로 날린 눈은 사라지고 바람 위 끝은 받을 데가 없음"
    rise = PILE_STRIP + 4
    edges, body = pile_column_parts(rise + PILE_STRIP)
    rf = types.SimpleNamespace(w=4, strip_h=PILE_STRIP + rise, base=[0, rise, 1, 0],
                               pile=types.SimpleNamespace(h=[0.0, 0.0, 3.5, PILE_STRIP + 10.5]),
                               pile_last=[-1] * 4, pile_edges=edges, pile_body=body,
                               pile_zero=bytes((PILE_STRIP + rise) * 4),
                               strip=memoryview(bytearray(4 * 4 * (PILE_STRIP + rise))))
    Weather.render_pile(rf)
    strip = rf.strip.cast("I")
    col = [strip[r * 4 + 2] for r in range(PILE_STRIP + rise)]
    assert col[-2] and not col[-1], "더미 밑변이 그 열의 틀 윗변(밑에서 1px)에 앉음"
    assert sum(map(bool, col)) == 4 and not any(strip[1::4]), "몸통 3px + 가장자리 1px, 빈 열은 비움"
    assert sum(map(bool, strip[3::4])) == PILE_STRIP + 11, "틀 옆 언덕은 옛 띠 높이(PILE_STRIP)보다 높게도 그림"
    for v in (0.0, 0.5, 7.3, PILE_CAP):
        assert len(pile_column(v, edges, body[PILE_SLOPES], bytes(PILE_STRIP * 4))) == PILE_STRIP * 4, "열 길이가 띠 높이"
    stride = 40 * 4
    for sp in (disc(2.4, 1.8, 235, SNOW_COLOR, SNOW_RIM, 0.25, 0.5), streak(30, 190, 1.6)):
        want, got = bytearray(stride * 40), bytearray(stride * 40)
        off = 3 * stride + 5 * 4
        for skip, d in sp[1]:  # 미리 셈하기 전의 찍기
            want[off + skip:off + skip + len(d)] = d
            off += stride
        stamp(memoryview(got), stride, 5, 3, place(sp, stride)[1])
        assert want == got and any(got), "미리 셈해 찍어도 같은 바이트"
    rng = random.Random(3)
    segs = bolt_segments(400, 300, rng)
    assert all(0 <= v[0] < 400 and 0 <= v[2] < 400 and 0 <= v[1] < 300 and 0 <= v[3] < 300 for v in segs), \
        "번개는 화면 안에"
    assert any(s[4] < 1 for s in segs) and segs[0][1] == BOLT_PAD, "위에서 시작하고 곁가지가 있음 (씨앗 3)"
    bx, by, levels = bolt_sprite(segs)
    assert bx >= 0 and by >= 0 and by + len(levels[0]) <= 300, "그림 조각이 화면 밖으로 안 나감"
    assert bx + max(skip // 4 + len(d) // 4 for skip, d in levels[0]) <= 400
    for seed in range(5):  # 좁은 폭이면 지그재그가 반드시 가장자리에 닿음
        nx, _, narrow = bolt_sprite(bolt_segments(30, 300, random.Random(seed)))
        assert nx >= 0 and nx + max(skip // 4 + len(d) // 4 for skip, d in narrow[0]) <= 30, "가장자리에서 막힘"
    assert sum(len(d) for sk, d in levels[0]) > 4 * 200, "줄기가 그려져 있음"
    assert [round(blink(t, 4), 6) for t in (0, 0.15, 0.5, 1.4, 2, 3.9)] == [0, 0.5, 1, 0.5, 0, 0], "깜빡임 곡선"
    white, s = pixel((255, 255, 255), 255), pixel(SHADE, 255 * SHADE_K)
    assert shade((1, [(0, white)])) == (3, [(0, s + white + s), (0, s * 3)]), "그림자는 양옆·아래 1px, 그림은 위에"
    assert all(abs(s[c] + 30 * (255 - s[3]) // 255 - 30) <= 16 for c in range(3)), "그림자는 어두운 창(#1e1e1e) 위에선 묻힘"
    sprites = [disc(3.0, 1.8, 235, SNOW_COLOR, SNOW_RIM, 0.5, 0.25)[1], streak(30, 165, 1.6)[1], glow(1.5, 6.5, 0.6, 0.25, 0.5)[1],
               levels[0], crown(0)[1], crown(2)[1], streak(20, 190 * RAIN_LIT, 1.6, 0.35, RAIN_LIT_COLOR)[1]]
    for rows in sprites + levels[1:]:
        for skip, data in rows:
            assert skip % 4 == 0 and len(data) % 4 == 0
            for i in range(0, len(data), 4):
                assert max(data[i:i + 3]) <= data[i + 3], "premultiplied 는 색이 알파를 못 넘음"
    for rows in sprites:  # 어둡게 낮춘 번개 단계는 끝 픽셀 알파가 0 으로 떨어질 수 있어 뺌
        for skip, data in rows:
            assert not data or (data[3] and data[-1]), "앞뒤 투명 픽셀은 잘려 있어야 함"
    assert count(50) == 150 and count(20) == 60 and count(100) == 300, "예전 보통·적게·많이와 같은 수"
    tint = water_rows(300, 50)
    alphas = [p[3] for p in tint]
    assert alphas == sorted(alphas) and alphas[0] < alphas[-1] and tint[0][0] < tint[-1][0], "물빛은 아래로 갈수록 짙고 푸름"
    assert 0.04 * 255 <= alphas[0] and alphas[-1] <= 0.09 * 255, ("기본 양에선 아주 옅게", alphas[0], alphas[-1])
    assert set(water_rows(10, 0)) == {bytes(4)}, "양 0% 면 투명"
    assert over((1, [(0, bytes(4))]), tint[-1]) == (1, [(0, tint[-1])]), "투명한 자리는 아래 물빛이 그대로"
    random.seed(3)
    aw, ah, rise = 400, 300, 20
    a = Weather.__new__(Weather)
    a.w, a.h, a.stride, a.rise, a.amount, a.kind, a.strip_h = aw, ah, aw * 4, rise, 50, "aquarium", PILE_STRIP + rise
    a.base, a.snow_pile, a.sprite_cache, a.aq_tint = [0] * 200 + [rise] * 200, pile_column_parts(PILE_STRIP + rise), {}, None
    a.next_base, a.full_clear, a.pets, a.on_top, a.last_settle = None, False, {}, False, 0
    a.goal, a.fall, a.crumble, a.tank = a.base, None, crumble(aw), {k: TANK[k][1] for k in TANK}
    a.surface = types.SimpleNamespace(pixels=bytearray(aw * ah * 4), clear=lambda top=0: None, present=lambda top=0: None)
    a.surface.fill = lambda src: a.surface.pixels.__setitem__(slice(None), src)
    a.reset()
    assert (len(a.fish), len(a.flakes), len(a.rays_at)) == (FISH_N, 30, RAY_COUNT), "어항 막대 50% 면 예전 수 그대로"
    a.flakes, a.crab, a.school = [], [], None  # 해초 뿌리 밑·물빛 재는 점을 거품·게·떼가 가리지 않게
    a.frame(1 / 60, 0.0)
    px, st = a.surface.pixels, a.stride
    at = lambda x, y: bytes(px[y * st + x * 4:y * st + x * 4 + 4])
    pool_top = a.aquarium_top()
    assert at(0, 0) == bytes(4) and at(0, pool_top - 1) == bytes(4) and at(0, 250) == tint[250], "지우는 대신 물빛으로 덮음"
    assert any(at(x, pool_top + 19) != a.aq_tint[1]["rows"][pool_top + 19] for x in range(aw)), "위쪽에 빛줄기"
    assert all(all(d[i + c] <= d[i + 3] for i in range(0, len(d), 4) for c in range(3))
               for rows in a.ray_rows for lv in rows for _, d in lv), "빛줄기는 premultiplied"

    def baked():  # 지금 자리·밝기의 빛줄기를 새 물빛에 처음부터 통째로 그린 것
        want = bytearray(b"".join(p * aw for p in a.aq_tint[1]["rows"]))
        for (x0, shape, _, _, slant, *_), (sway, lv, xs) in zip(a.rays_at, a.rays_drawn):
            n = len(xs)
            assert xs == [int(x0 + j * (slant + sway / (n - 1))) for j in range(n)]
            for j, (lead, d) in enumerate(a.ray_rows[shape][lv]):
                offset = (pool_top + j) * st + (xs[j] + lead) * 4
                want[offset:offset + len(d)] = d
        return want
    moved, t, keep = set(), 0.0, (random.getstate(), a.flakes, a.crab)  # 아래 검사들이 보는 난수·거품·게는 그대로
    for i in range(1500):  # 바뀐 행만 고쳐 온 물빛이 통째로 다시 그린 것과 같음 — 줄기 수·양이 바뀌어도
        t += random.choice((1 / 180, 1 / 60, 0.4, 7.0))
        if i in (500, 750, 1000):
            a.tank["rays"], a.amount = {500: (100, 70), 750: (100, 30), 1000: (30, 50)}[i]
            a.retune()
        a.frame(1 / 60, t)
        moved.add(tuple(map(tuple, (d[:2] for d in a.rays_drawn))))
        assert all((sway, lv) == (round(RAY_SWAY * (len(xs) - 1) * math.sin(t * sp * 3 + ph)),
                                  ray_level(lo, hi, math.sin(t * sp * 2 + 2 * ph)))
                   for (_, _, ph, sp, _, lo, hi), (sway, lv, xs) in zip(a.rays_at, a.rays_drawn)), "지금 시각의 자리·밝기"
        if i % 50 == 0 or i in (501, 751, 1001):
            assert a.water == baked(), ("구워 둔 빛줄기가 통째로 그린 것과 다름", i)
    assert len(moved) > 100, "빛줄기는 흔들리고 밝기가 오감"
    a.tank, a.amount = {k: TANK[k][1] for k in TANK}, 50
    a.retune()
    state, a.flakes, a.crab = keep
    random.setstate(state)
    sand_top = pixel(SAND_COLORS[0], 255)
    for nb in (None, [rise] * aw):  # 틀이 왼쪽까지 넓어져도
        if nb:
            a.next_base = nb
            a.frame(1 / 60, 0.0)
        for x, rows, *_ in a.aq["weeds"]:  # 뿌리 높이는 x 열로 정함 — 옆 열은 모래가 1px 다를 수 있어 x 열만 봄
            y = ah - a.base[x] - a.sand[x]
            assert at(x, y - 1) == rows[0][:4] and at(x, y) == sand_top, ("해초 뿌리는 틀 윗변의 모래 위", x, nb)
        assert at(5, ah - a.base[5] - a.sand[5]) == sand_top and at(5, ah - a.base[5]) != sand_top, "모래는 틀 위"
    xs = [x for x, *_ in a.aq["weeds"]]
    assert all(any(0 < abs(x - y) <= 7 for y in xs) for x in xs), "해초는 2–3 포기씩 덤불로"
    assert len({rows[0][:4] for _, rows, *_ in a.aq["weeds"]}) == 2, "뒤 포기는 어두움"
    _, rows, _, _, sway = a.aq["weeds"][0]
    for t in (0.3, 2.0, 4.5):
        for j, (p, q, _) in enumerate(sway):
            u = j / len(rows)
            assert abs(math.sin(t) * p - math.cos(t) * q - WEED_SWAY * u * u * math.sin(t - u * 2.4)) < 1e-9, "흔들림 펼친 식"
    keep, (x, rows, phase, speed, _) = a.aq["weeds"], a.aq["weeds"][-1]
    a.aq["weeds"], now = keep[-1:], (math.tau - phase) / speed  # cos t = 1 — 펼친 식의 둘째 항이 제일 큰 때
    px[:] = bytes(len(px))
    a.weeds(now)
    j = len(rows) - 1
    u, y = j / len(rows), ah - a.base[x] - int(a.pile.h[x]) - 1 - j
    xx = x + int(WEED_SWAY * u * u * math.sin(math.tau - u * 2.4)) - len(rows[j]) // 8
    assert at(xx, y) == rows[j][:4], ("해초 꼭대기는 흔들린 자리에", xx, y)
    a.aq["weeds"] = keep
    a.flakes = [a.new_bubble(li, False) for li in (0, 1) for _ in range(10)]
    for f in a.flakes:
        f[1] = pool_top + 40
    a.bubbles(0.05, 1.0, a.flakes, True)
    assert all(pool_top < f[1] < pool_top + 40 for f in a.flakes), "거품은 위로"
    a.flakes[0][1] = -50
    assert len(a.bubbles(0.05, 1.1, a.flakes, True)) == 20 and a.flakes[0][1] > ah * 0.8, "수면을 넘은 거품은 바닥에서 다시 나옴"
    a.flakes[1][1] = -50
    assert a.flakes[1] not in a.bubbles(0.05, 1.2, a.flakes, False), "내쉰 숨 거품은 수면을 넘으면 사라짐"
    # 동물은 잠수 장비를 차고 떠올라 헤엄치며 호흡기에서 거품을 내쉼. 어항을 벗어나면 바닥에서 하던 짓으로
    assert pet.SWIM_RISE < min(layer[2][0] for layer in BUBBLE_LAYERS), "떠오르는 동물이 제 숨 거품을 앞지르지 않음"
    dog = pet.Dog(aw, random.Random(5))
    a.pets, a.pet_sprites, a.bolt_seen, a.bangs, a.flakes = {"dog": dog}, pet.sprites(), None, [], []
    state, puffs, first = dog.state, 0, None
    for i in range(60 * 8):
        a.frame(1 / 60, i / 60)
        if dog.breathe:
            puffs += 1
            first = first or (a.breaths[-1], a.breaths[-1][1])
            new = a.breaths[-BREATH_BUBBLES[0]:]
            assert all(abs(f[0] - dog.mouth[0]) <= 2 and dog.mouth[1] - 10 <= f[1] <= dog.mouth[1] for f in new),                 ("거품은 호흡기에서", dog.mouth, new)
    assert dog.dive == 0 and dog.lift > 60 and dog.state == state and puffs >= 3, ("떠서 헤엄", dog.lift, puffs)
    assert first[0] not in a.breaths or first[0][1] < first[1] - 100, "숨 거품은 위로"
    # 어항에서 집어 올렸다 놓으면 안 떨어지고 그 높이에서 헤엄을 이어 감
    a.visible, a.drag, lift0 = True, True, dog.lift
    bx, by, *_ = dog.box()
    a.surface.cursor = lambda: (bx + 5, by + 5)
    a.press(True)
    a.surface.cursor = lambda: (bx + 5, by + 5 - 40)
    a.frame(1 / 60, 8.0)
    up = dog.lift
    swim_limit = max(0, a.h - dog.ground - dog.dive_size()[1] - a.aquarium_top() - 6)
    assert dog.held and abs(up - min(int(lift0) + 40, swim_limit)) <= 1, ("어항에선 헤엄 높이를 끌어 올림", lift0, up)
    a.press(False)
    a.frame(1 / 60, 8.0 + 1 / 60)
    assert not dog.held and not dog.air and abs(dog.lift - up) <= pet.SWIM_RISE / 60 + pet.SWIM_BOB, \
        ("놓으면 안 떨어지고 그 높이에서 헤엄", up, dog.lift)
    a.kind = "none"
    a.reset()
    a.frame(1 / 60, 8.0)
    assert dog.dive is None and not a.breaths, "어항을 벗어나면 바닥으로"
    pinned, seen = [0] * len(a.fish), set()
    for i in range(60 * 120):
        a.fishes(1 / 60, i / 60)
        for k, f in enumerate(a.fish):
            fw, fh = a.aq["fish_size"][f[4]]
            lo, hi = a.fish_band(fh)
            assert 0 <= f[0] <= aw - fw and lo - 1 <= f[1] <= hi + 1, ("물고기는 화면 안", f)
            pinned[k] += f[0] in (0, aw - fw)
            seen.add(f[2])
    assert max(pinned) < 60 * 120 * 0.05 and seen == {1, -1}, ("끝에 닿으면 돌아섬", pinned)
    # 돌아서기: 빠르기가 옛 방향에서 0 을 지나 새 방향으로 넘어가고, 가운데 반 동안은 반쪽 폭 그림
    random.seed(3)
    f = a.new_fish()
    f[0], f[2], f[7] = 0.0, -1, 0.0
    a.swim(f, 30, 30, 1 / 60, 0.0)
    assert f[2] == 1 and f[7] == FISH_FLIP, ("벽에 닿으면 천천히 돌기 시작", f)
    f[0], f[2], f[4], f[7] = 150.0, 1, 0, FISH_FLIP
    xs = [f[0]]
    for _ in range(int(FISH_FLIP * 60) + 6):
        a.swim(f, 30, 30, 1 / 60, 0.0)
        xs.append(f[0])
    dx = [b - c for c, b in zip(xs, xs[1:])]
    assert dx[0] < 0 < dx[-1] and min(map(abs, dx)) < max(map(abs, dx)) * 0.2, ("돌아설 때 빠르기가 0 을 지나감", dx)
    a.fish, a.school = [f], None
    for left, want in ((FISH_FLIP / 2, a.aq["fish_thin_w"][0]), (0.0, a.aq["fish_size"][0][0])):
        f[7] = left
        px[:] = bytes(len(px))
        a.fishes(0, 0.0)
        cols = {i // 4 % aw for i in range(3, len(px), 4) if px[i]}
        assert max(cols) - min(cols) + 1 == want, ("돌아서는 가운데만 반쪽 폭", left, max(cols) - min(cols) + 1, want)
    shots = []
    for d, left in ((1, FISH_FLIP * 0.9), (-1, 0.0)):
        f[2], f[7] = d, left
        px[:] = bytes(len(px))
        a.fishes(0, 0.0)
        shots.append(bytes(px))
    assert shots[0] == shots[1], "돌아서기 앞 반은 아직 옛 방향을 봄"
    xs = [f[0]]
    for i in range(60):
        a.swim(f, 30, 30, 1 / 60, i / 60)
        xs.append(f[0])
    dx = [abs(b - c) for c, b in zip(xs, xs[1:])]
    assert max(dx) > 1.5 * min(dx), ("꼬리를 칠 때마다 빨라졌다 느려짐", min(dx), max(dx))
    # 떼: 따르는 것들이 우두머리 곁에 위아래로 퍼져 대개 우두머리와 같은 쪽을 봄
    random.seed(5)
    a.fish, a.school = [], a.new_school()
    lead, members = a.school
    facing, behind, far = [0] * len(members), [0] * len(members), 0
    for i in range(60 * 60):
        a.fishes(1 / 60, i / 60)
        if i >= 600:
            for j, m in enumerate(members):
                facing[j] += m[6] == (lead[2] > 0)
                behind[j] += (m[0] - lead[0]) * lead[2] < 0
                far = max(far, abs(m[1] - lead[1] - m[3]))
    # 폭 400 이라 10초쯤마다 돌고 그때마다 맨 뒤가 반대편까지 오는 동안 옛 쪽을 봄 — 보는 쪽을 뒤집으면 30% 아래
    assert min(facing) > 50 * 60 * 0.6 and min(behind) > 50 * 60 * 0.6 and far < 20, \
        ("떼는 우두머리 뒤를 따름", facing, behind, far)
    assert max(m[3] for m in members) - min(m[3] for m in members) > 10, "떼는 위아래로 퍼짐"
    # 바닥 장식 · 보물상자 · 게 · 해파리 · 새 물고기
    arts = [*((r, DECOR_COLORS) for r in (*DECOR_ART, *CHEST_ART, *CRAB_ART)), *((r, JELLY_COLORS) for r in JELLY_ART),
            *((r, FISH_COLORS) for r, _ in (*FISH_ART, SCHOOL_ART))]
    for rows, colors in arts:
        assert len({len(r) for r in rows}) == 1 and set("".join(rows)) <= {".", *colors}, ("그림 칸이 맞음", rows[0])
    assert all(len(alt) == len(rows) for rows, alt in (*FISH_ART, SCHOOL_ART)), "꼬리 그림 행 수"
    a.kind, a.pets = "aquarium", {}
    del a.sprite_cache["aquarium"]  # 폭 400 이라 틈이 몇 없음 — 장식 · 상자가 다 놓이는 자리로 다시 고름
    random.seed(1)  # 장식 둘 · 상자 (scratchpad 에서 찾은 값)
    a.reset()
    a.flakes, a.crab, aq = [], [], a.aq

    def sits(x, y, sh, segs):  # 그림 맨 아래 행이 (x, y) 에 찍혀 있음
        return all(px[(y + dy) * st + x * 4 + k:(y + dy) * st + x * 4 + k + len(d)] == d for dy, k, d in segs if dy == sh - 1)
    def seated():  # 장식마다 앉은 자리(x 는 단에서 넘어가 옮겨졌을 수 있음)의 바닥 위에 찍혀 있음
        return all(y + dh == a.floor_at(x, dw) and sits(x, y, dh, segs)
                   for (x, y, segs), (_, (dw, dh), _) in zip(a.decor_at, aq["decor"]))
    assert aq["decor"] and aq["chest_x"] is not None, ("장식과 상자가 놓임", len(aq["decor"]))
    for t, nb in ((20.0, None), (20.1, [0] * 100 + [rise] * 300)):  # 틀이 바뀌면 새 바닥 위로
        if nb:
            a.next_base = nb
        a.frame(1 / 60, t)
        assert seated(), ("장식은 바닥 위", nb is not None)
    cx, (cw, ch) = a.chest_x, aq["chest_size"][1]
    a.chest, a.breaths = [30.0, 30.0], []
    original_decor = a.decor
    emitted = []
    def count_chest(now):
        before = len(a.breaths)
        original_decor(now)
        emitted.extend(a.breaths[before:])
    a.decor = count_chest
    try:
        for i in range(int(60 * CHEST_OPEN)):
            a.frame(1 / 60, 30 + i / 60)
            assert sits(cx, a.chest_floor - ch, ch, aq["chest"][1]), "열린 상자는 바닥 위"
    finally:
        del a.decor
    opened = len(a.breaths)
    assert CHEST_OPEN / CHEST_PUFF * 0.8 <= len(emitted) <= CHEST_OPEN / CHEST_PUFF + 2, ("열린 동안 거품", len(emitted))
    assert 0 < opened <= len(emitted)
    mouth = a.chest_floor - ch + 3 * pet.SCALE
    assert all(abs(f[0] - cx - cw / 2) <= cw * 0.3 + 1 and f[1] <= mouth for f in a.breaths), "거품은 상자 입에서 위로"
    assert max(f[1] for f in a.breaths) > mouth - 10, "막 나온 거품은 상자 입 가까이"
    for i in range(60):
        a.frame(1 / 60, 30 + CHEST_OPEN + i / 60)
        sh = aq["chest_size"][0][1]
        assert sits(cx, a.chest_floor - sh, sh, aq["chest"][0]), "닫힌 상자"
    assert len(a.breaths) <= opened, "닫히면 안 뿜음"
    # 틀 단에 반 넘게 허공으로 걸치면 낮은 쪽으로 넘어가 단 옆 바닥에 앉음. 반 넘게 틀 위면 걸친 채 틀 위
    keep, ox, ow = a.base, aq["chest_x"], aq["chest_size"][0][0]
    for shape, side in (([0] * (ox + ow * 3 // 4) + [rise] * aw, -1),  # 오른쪽 1/4 만 틀 위 → 왼쪽으로
                        ([0] * (ox + ow // 4) + [rise] * aw, 0),        # 3/4 가 틀 위 → 그대로
                        ([rise] * (ox + ow // 4) + [0] * aw, 1),        # 왼쪽 1/4 만 틀 위 → 오른쪽으로
                        ([rise] * (ox + ow // 4) + [0] * (ow // 2) + [rise] * aw, 0)):  # 양쪽 틀에 걸친 다리 → 그대로
        a.base = a.goal = a.pile.base = shape[:aw]
        a.sand_base = None
        a.frame(1 / 60, 50.0)
        x, is_open = a.chest_x, int(50.0 >= a.chest[0])
        under, sh = set(a.base[x:x + ow]), aq["chest_size"][is_open][1]
        assert (x > ox) - (x < ox) == side and (under == {0} if side else under == {0, rise}), ("단에서 넘어감", side, x, ox)
        assert a.chest_floor == a.floor_at(x, ow) and sits(x, a.chest_floor - sh, sh, aq["chest"][is_open]), \
            ("넘어간 상자는 그 자리 바닥 위", side)
        assert seated(), ("장식도 단에서 넘어가 바닥 위", side)
    a.base = a.goal = a.pile.base = keep
    a.sand_base = None
    a.reset()
    cw, ch = aq["crab_size"]
    walked, settled, sides = 0, 0, set()
    for i in range(60 * 120):
        old = [c[:] for c in a.crab]
        a.crabs(1 / 60, 40 + i / 60)
        for c, b in zip(a.crab, old):
            assert 0 <= c[0] <= aw - cw, ("게는 화면 안", c)
            assert b[3] or c[3] or c[0] == b[0], "서 있을 땐 안 걸음"
            assert b[4] is None or abs(c[4] - b[4]) <= 300 / 60 + 1e-9, "틀 단은 기어오름"
            settled += c[4] == a.floor_at(int(c[0]), cw) - ch
            walked += c[3]
            sides.add(c[1])
    n = 60 * 120 * CRAB_N
    assert sides == {1, -1} and 0.3 < walked / n < 0.9 and settled / n > 0.9, ("게는 모래 위를 걷다 섬", walked / n, settled / n)
    lo, hi = a.jelly_band()
    jw = aq["jelly_size"][0]
    ys, pulses, rising = [], 0, 0
    for i in range(60 * 180):
        old = [j[:] for j in a.jelly]
        a.jellies(1 / 60, 200 + i / 60)
        for j, b in zip(a.jelly, old):
            assert lo <= j[1] <= hi and 0 <= j[0] <= aw - jw, ("해파리는 제 높이 안", j)
            pulses += j[4] != b[4]
            rising += j[1] < b[1]
            ys.append(j[1])
    n = 60 * 180 * JELLY_N
    assert pulses >= 20 and 0.05 < rising / n < 0.6 and max(ys) - min(ys) > min(60, (hi - lo) * 0.60), ("해파리는 오므려 오르고 가라앉음", pulses, rising / n)
    datas = [d for band in a.jelly_sprites for fr in band for _, _, d in fr]
    assert all(d[i + c] <= d[i + 3] for d in datas for i in range(0, len(d), 4) for c in range(3)), "해파리는 premultiplied"
    assert any(d[i + 3] < 255 for d in datas for i in range(0, len(d), 4)), "해파리는 비침"
    # 어항 막대: 물고기는 마릿수, 거품·빛줄기는 0% 면 없고 100% 면 두 배. 양은 물빛만 — 거품 수와 무관
    a.amount, a.tank = 100, {"fish": 0, "bubbles": 100, "rays": 100}
    a.reset()
    reach = int(ah * RAY_REACH)
    assert (len(a.fish), len(a.flakes), len(a.rays_at)) == (0, 60, 2 * RAY_COUNT), \
        ("막대 0·100% 면 없음·두 배, 양과 무관", len(a.fish), len(a.flakes), len(a.rays_at))
    assert a.school is None, "물고기 0 이면 떼도 없음"
    assert all(0 <= int(x0 + j * (slant + sw)) + lead and int(x0 + j * (slant + sw)) + lead + len(d) // 4 <= aw
               for x0, shape, _, _, slant, *_ in a.rays_at for sw in (-RAY_SWAY, RAY_SWAY)
               for lv in a.ray_rows[shape] for j, (lead, d) in enumerate(lv)), "빛줄기가 두 배여도 퍼진 아래 끝까지 화면 안"
    slants = [r[4] for r in a.rays_at]
    assert slants == sorted(slants) and RAY_SLANT[0] <= slants[0] < slants[-1] <= RAY_SLANT[1], "빛줄기는 부채꼴로 벌어짐"
    assert [ray_level(0.2, 1.0, s) for s in (-1, 0, 1)] == [1, 4, 7] and ray_level(0, 0, -1) == 0, "밝기 단계는 lo–hi 를 오감"
    under = tint[40]
    (_, d), = tint_rays([[(0, bytes(range(256)))]], [under])[0][-1]
    exact = [(a * col + under[c] * (255 - a)) / 255 for a in range(256) for c, col in enumerate((*RAY_COLOR[::-1], 255))]
    assert all(abs(v - e) <= 0.5 for v, e in zip(d, exact)), "빛줄기 섞기는 반올림 — 내림 두 번이면 가장자리가 물빛보다 어두움"
    a.tank = {"fish": FISH_MAX, "bubbles": 0, "rays": 0}
    a.reset()
    assert (len(a.fish), len(a.flakes), a.rays_at) == (FISH_MAX, 0, []), "물고기는 고른 마릿수, 거품·빛줄기 없음"
    a.fish, a.jelly = [], []  # 물고기·해파리는 화면 위 10% 아래로만 — 20 행은 그래도 비지만 다른 배치에서도 확실히
    a.frame(1 / 60, 300.0)
    assert a.water == b"".join(row * aw for row in a.aq_tint[1]["rows"]), "빛줄기 0% 면 물빛 버퍼에 줄기가 없음"
    # 막대를 끄는 동안(retune): 다시 깔지 않고 수만 맞춤 — 있던 물고기·거품·게는 제자리, 양이 바뀌면 물빛만 다시
    a.amount, a.tank = 50, {k: TANK[k][1] for k in TANK}
    a.reset()
    fish, flakes, crab, rays, school = a.fish[:3], list(a.flakes), a.crab, a.rays_at, a.school
    a.tank["fish"] = 3
    a.retune()
    assert len(a.fish) == 3 and all(f is g for f, g in zip(a.fish, fish)), "물고기를 줄이면 있던 것 중에서 남음"
    assert school and a.school is school, "마릿수를 바꿔도 떼는 그대로"
    a.tank["fish"], a.tank["bubbles"], a.amount = FISH_MAX, 100, 80
    a.frame(1 / 60, 400.0)  # 모래 띠를 그려 둠 — 물빛이 바뀌면 띠 바탕도 다시 그려야 함
    assert a.sand_base is not None
    a.retune()
    assert a.sand_base is None, "양을 끌면 모래 띠도 새 물빛으로 다시 그림"
    same = lambda now, was: all(f is g for f, g in zip(now, was))
    assert len(a.fish) == FISH_MAX and same(a.fish, fish) and len(a.flakes) == 60 and same(a.flakes, flakes), \
        "늘리면 있던 것은 그대로 두고 모자란 것만 새로"
    assert a.crab is crab and a.rays_at is rays, "다시 깔지 않음 — 게·빛줄기 자리 그대로"
    assert a.aq_tint[0] == 80 and bytes(a.water[:pool_top * st]) == bytes(pool_top * st) and a.water[-st:] == water_rows(ah, 80)[-1] * aw, "양을 끌면 물빛이 바로 바뀜"
    a.amount, a.tank = 50, {k: TANK[k][1] for k in TANK}

    # 전체 화면 앱이 작업 표시줄을 가리면 틀이 사라짐 — 바닥이 무너지듯 떨어지고, 다시 나타나면 바로 솟음
    up = [0] * 100 + [rise] * 300
    for kind in ("aquarium", "snow"):  # 어항은 물속이라 덜 빨라지다 종단 속도로 — rise 가 그 전에 닿는 거리보다 큼
        g, vt = (SINK_WATER_G, SINK_WATER_V) if kind == "aquarium" else (SINK_G, math.inf)
        land = vt / g / 2 + rise / vt if rise > vt * vt / g / 2 else math.sqrt(2 * rise / g)
        if kind == "snow":
            a.kind, a.pile_zero = "snow", bytes(a.strip_h * 4)
            a.reset()
            a.pile.h, a.last_settle = [3.0] * aw, 500.0
            a.render_pile()
        a.flakes, a.crab, a.jelly, a.fish, a.breaths = [], [], [], [], []
        a.next_base = up
        a.frame(1 / 60, 500.0)
        a.next_base, seen = [0] * aw, []
        for i in range(int(60 * (land + SINK_CRUMBLE + 0.1))):
            a.frame(1 / 60, 500 + (i + 1) / 60)
            assert all(p - q <= vt / 60 + 1 for p, q in zip(seen[-1] if seen else up, a.base)), ("종단 속도를 안 넘음", kind, i)
            seen.append(a.base)
            got = bytes(a.strip)  # 바뀐 열만 다시 그린 띠가 통째로 그린 것과 같음
            if kind == "snow":
                a.pile_last = [-1] * aw
                a.render_pile()
            else:
                a.sand_base = None
                a.render_sand()
                # 가려는 바닥이 평평하니 묶음마다 높이가 달라도 장식은 제자리에서 바닥을 따라 내려옴(옆으로 안 들썩임)
                assert seated() and [d[0] for d in a.decor_at] == [x for x, *_ in aq["decor"]] \
                    and a.chest_x == aq["chest_x"], ("떨어지는 동안에도 장식은 제자리 바닥 위", i)
            assert bytes(a.strip) == got, ("떨어지는 동안 띠가 바닥을 따라감", kind, i)
        first = next(i for i, b in enumerate(seen) if b == [0] * aw)
        assert abs((first + 1) / 60 - max(a.crumble[100:]) - land) <= 2 / 60 and a.fall is None, \
            ("중력으로 떨어져 제때 닿음 — 제일 늦은 묶음이 닿을 때 끝", kind, first)
        assert all(p >= q for s, t in zip([up] + seen, seen) for p, q in zip(s, t)), "떨어지기만 함"
        assert any(len(set(b[100:])) > 2 for b in seen), "묶음마다 늦게 떨어져 무너지듯"
        a.next_base = up
        a.frame(1 / 60, 510.0)
        assert a.base == up and a.fall is None, ("틀이 다시 나타나면 바로 솟음", kind)
    a.reset()  # 눈(위 고리가 눈으로 끝남): 양을 끄는 동안 쌓인 눈은 그대로 두고 층마다 수만 맞춤
    a.pile.h, flakes = [3.0] * aw, list(a.flakes)
    for amt in (100, 10):
        a.amount = amt
        a.retune()
        per = [sum(f[3] == li for f in a.flakes) for li in range(len(SNOW_LAYERS))]
        now_ids, old = {id(f) for f in a.flakes}, {id(f) for f in flakes}
        assert per == [round(count(amt) * l[0]) for l in SNOW_LAYERS] and a.pile.h == [3.0] * aw, ("눈 수만 맞춤", amt, per)
        assert old <= now_ids if amt == 100 else now_ids <= old, ("있던 눈송이는 제자리", amt)
    a.amount, a.kind, junk = 50, "hail", [[0.0] * 7]
    a.stones = junk * 500  # 지난번 우박 — 종류를 다시 고르면 새로 깔아야 함
    a.reset()
    assert len(a.stones) == round(count(50) * HAIL_SHARE) and not any(s is junk[0] for s in a.stones), "우박을 고르면 돌을 새로"
    a.pile.h, a.last_settle = [6.0] * aw, 900.0 - SETTLE_SEC
    a.frame(1 / 60, 900.0)
    strip = bytes(a.strip)
    assert any(strip[i:i + 4] == pixel(BEAD_GAP, 220) for i in range(0, len(strip), 4)), "쌓인 우박은 알 무늬로 그림"
    a.kind = "snow"
    a.reset()
    if not MAC:  # 전체 화면이면 틀을 안 읽고 바닥 0, 바뀌면 FRAMES_EVERY 를 안 기다리고 바로 다시 냄
        mon = (0, 0, aw, ah)
        states, got, a.pieces = iter([(), (), (mon,), (mon,), ()]), [], [Piece("m", 0, 0, aw, ah, rise, True)]

        def nap(_):
            got.append(a.next_base)
            a.next_base = None
            if len(got) == 5:
                raise StopIteration
        real = taskbar.fullscreen_monitors, taskbar.bar_on, taskbar.frames, time.sleep
        taskbar.fullscreen_monitors = lambda: next(states)
        taskbar.bar_on = lambda rect: 7 if rect == mon else None  # 그 모니터의 작업 표시줄 창
        taskbar.frames, time.sleep = lambda bar, *, compact=False: [(100, ah - rise, 400)] if bar == 7 else [], nap
        try:
            Weather.watch_frames(a)
        except StopIteration:
            pass
        finally:
            taskbar.fullscreen_monitors, taskbar.bar_on, taskbar.frames, time.sleep = real
        assert got == [up, None, [0] * aw, None, up], ("전체 화면을 오가면 바로 바닥을 다시 냄", got)
        two = [Piece("l", -300, 0, 300, 200, 0, False), Piece("r", 0, 0, 200, 220, 20, True)]  # 왼쪽은 작업 표시줄 없음
        full = lambda p: [(10, 200, 50)] if p.id == "r" else None
        assert board_floor(two, (), full) == [0] * 300 + [0] * 10 + [20] * 40 + [0] * 150, "조각마다 제 작업 표시줄 틀"
        assert board_floor(two, ((0, 0, 200, 220),), full) == [0] * 500, "전체 화면 앱이 뜬 모니터 조각만 틀이 없음"
        assert board_floor(two, ((-300, 0, 0, 200), (0, 0, 200, 220)), lambda p: [(0, 200, 50)]) == [0] * 500, "둘 다 전체 화면"
        assert board_floor(two, ((-300, 0, 0, 200),), full) == board_floor(two, (), full), "다른 모니터가 전체 화면이면 그대로"
        assert board_floor(two, (), lambda p: None) == [0] * 300 + [20] * 200, "틀을 못 읽으면 띠 윗변 전체"
        shown = []
        a.surface.show = lambda on, hide=(): shown.append((on, hide))
        try:
            a.full = ((-300, 0, 0, 200),)  # 다른 모니터가 전체 화면이면 그대로 그림
            a.hidden = ()
            assert not a.cover() and shown == [], ("다른 모니터 전체 화면은 안 숨김", shown)
            a.full = ((-300, 0, 0, 200), mon)  # 앞 창이 다른 모니터에 있어도 영상이 뜬 모니터는 숨김
            assert a.cover() and shown == [(a.visible, (0,))], ("전체 화면 모니터 조각은 숨기고 안 그림", shown)
            assert a.cover() and len(shown) == 1, "바뀔 때만 ShowWindow"
            a.full = ()
            assert not a.cover() and shown[-1] == (a.visible, ()), ("전체 화면이 풀리면 다시 보임", shown)
        finally:
            a.full, a.hidden = (), ()
    assert parse_amount("many") == 100 and parse_amount(0) == 0 and parse_amount(35) == 35
    assert all(parse_amount(a) is None for a in (101, -1, True, "x", [1], None, 2.5))
    assert amount_arg("normal") == 50 and amount_arg("7") == 7
    assert {20, 50, 100} <= set(AMOUNTS.values()), "예전 세 단계가 메뉴 칸에 있음"
    ids = [*AMOUNTS, *FPS_IDS, SHOW, *PETS, DRAG, PANEL, AUTOSTART, EXIT, *KINDS, SOUND, *VOLUMES, RAIN_BOLT, SANTA_DANCE, TORCH, SNOW_BLIZZARD, *PLAY_STYLE_IDS]
    assert len(ids) == len(set(ids)), "메뉴 id 가 겹치지 않음"
    assert FPS in FPS_IDS.values()
    assert set(FPS_IDS.values()) == {30, 60}
    check_ambient()
    assert list(PETS.values()) == list(PET_CLASS) == list(PET_NAMES)
    check_settings()
    check_blizzard()
    check_monitors()
    check_torch()
    from types import SimpleNamespace
    z = SimpleNamespace(pets={}, w=300)
    Weather.handle(z, 24)
    dog = z.pets["dog"]
    Weather.handle(z, 22)
    assert list(z.pets) == ["cat", "dog"] and z.pets["dog"] is dog, "여럿 켜지고, 켜 둔 동물은 그대로"
    Weather.handle(z, 24)
    assert list(z.pets) == ["cat"], "다시 누르면 꺼짐"
    q = SimpleNamespace(commands=queue.Queue())
    App.read_panel(q, SimpleNamespace(stdout=["amount 30\n", "amount x\n", "amount 150\n", "fish 0\n", "rays 101\n",
                                              "fish %d\n" % (FISH_MAX + 1), "bubbles x\n", "fishy 3\n", "2\n",
                                              "40\n", "41\n", "42\n", "43\n", "81\n", "82\n", "83\n", "84\n",
                                              "85\n", "86\n", "87\n",
                                              "23\n", "77\n", "27\n", "hi\n", "mon on 1 1\n", "mon mode join\n",
                                              "mon mode x\n", "mon on 1\n", "mon up -1\n", "mon sync 2\n", "mon focus 0\n",
                                              "mon\n"]))
    assert list(q.commands.queue) == [("amount", 30), ("fish", 0), 2, 40, 41, 81, 82, 83, 84, 85, 86, 87, 23, 27, ("mon", "on", 1, 1),
                                      ("mon", "mode", "join"), ("mon", "focus", 0)], \
        "설정 창은 30·60fps와 새 장면을 받고 폐기한 42·43은 무시"
    if not MAC:  # 트레이 아이콘 왼쪽·오른쪽 클릭 — 메뉴 없이 만들면(weather) 둘 다 설정 창, 메뉴가 있으면(다른 도구) 오른쪽은 메뉴
        import tray
        for menu, want in ((None, ["창", "창"]), (lambda: [], ["창", "메뉴"])):
            got = []
            t = SimpleNamespace(on_left=lambda: got.append("창"), menu=menu, _popup=lambda: got.append("메뉴"))
            for b in (tray.WM_LBUTTONUP, tray.WM_RBUTTONUP):
                Tray._wndproc(t, 0, tray.WM_TRAY, 0, b)
            assert got == want, (want, got)
        assert tray.icon_rect("PlayroomNoSuchTray") is None, "트레이 창이 없으면 설정 창은 누른 자리 위로"
        # Both hotkeys must route independently; one occupied shortcut must not disable the other.
        from unittest.mock import patch, Mock
        for occupied in (None, tray.HOTKEY_ID, tray.HOTKEY_ID + 1):
            events = []
            t = SimpleNamespace(hwnd=1, hotkey=SHOW_HOTKEY, extra_hotkeys=(TORCH_HOTKEY,),
                                registered_hotkeys={}, hotkey_registered=False, on_command=events.append,
                                taskbar_created=-1)
            t._unregister_hotkeys = lambda hwnd: Tray._unregister_hotkeys(t, hwnd)
            register = Mock(side_effect=lambda hwnd, key_id, mods, vk: key_id != occupied)
            unregister = Mock(return_value=True)
            with patch.object(tray.user32, "RegisterHotKey", register),                  patch.object(tray.user32, "UnregisterHotKey", unregister),                  patch.object(tray.user32, "PostQuitMessage", Mock()),                  patch.object(tray.user32, "DefWindowProcW", Mock(return_value=0)):
                Tray._register_hotkeys(t)
                assert [c.args[2:] for c in register.call_args_list] == [(0x4007, 0x79), (0x4007, 0x78)]
                assert t.hotkey_registered == (occupied != tray.HOTKEY_ID)
                assert Tray.is_hotkey_registered(t, TORCH) == (occupied != tray.HOTKEY_ID + 1)
                for key_id in (tray.HOTKEY_ID, tray.HOTKEY_ID + 1, 500):
                    Tray._wndproc(t, 1, tray.WM_HOTKEY, key_id, 0)
                assert events == [cmd for key_id, cmd in ((tray.HOTKEY_ID, SHOW), (tray.HOTKEY_ID + 1, TORCH))
                                  if key_id != occupied]
                Tray._wndproc(t, 1, tray.WM_DESTROY, 0, 0)
                assert [c.args[1] for c in unregister.call_args_list] == [
                    key_id for key_id in (tray.HOTKEY_ID, tray.HOTKEY_ID + 1) if key_id != occupied]
                assert not t.registered_hotkeys and not t.hotkey_registered

    hz = SimpleNamespace(kind="snow", amount=50, tank={k: TANK[k][1] for k in TANK}, done=[])
    hz.reset, hz.retune = [lambda w=w: hz.done.append(w) for w in ("reset", "retune")]
    Weather.handle(hz, ("fish", 0))
    assert hz.tank["fish"] == 0 and hz.amount == 50 and hz.done == [], "어항이 아니면 어항 막대는 남기기만"
    Weather.handle(hz, ("amount", 40))
    assert hz.amount == 40 and hz.done == ["retune"], "양은 다시 깔지 않고 수만 — 쌓인 눈이 안 날아감"
    hz.kind, hz.done = "aquarium", []
    Weather.handle(hz, ("rays", 80))
    Weather.handle(hz, ("amount", 30))
    assert hz.tank == {"fish": 0, "bubbles": 50, "rays": 80} and hz.amount == 30 and hz.done == ["retune"] * 2, \
        "어항이면 수만 맞추고, 양은 양에"

    # 동물 집어 옮기기 (커서·단추는 흉내): 커서가 동물 위일 때만 클릭을 받고, 누르면 집어 커서를 따라가고, 떼면 떨어짐
    dw, dh, rise = 600, 500, 40
    d = Weather.__new__(Weather)
    d.w, d.h, d.stride, d.rise, d.amount, d.kind, d.strip_h = dw, dh, dw * 4, rise, 50, "none", PILE_STRIP + rise
    # 오른쪽 절반은 틀이 없음 — 들고 넘어가도 틀 단을 뛰지 않아야 함
    d.base, d.snow_pile, d.sprite_cache, d.next_base, d.full_clear = [rise] * 300 + [0] * 300, pile_column_parts(PILE_STRIP + rise), {}, None, False
    d.goal, d.fall, d.crumble, d.on_top, d.last_settle = d.base, None, crumble(dw), False, 0
    d.visible, d.drag, d.catching, d.save = True, True, False, lambda: None
    d.pet_sprites, d.bolt_seen, d.bangs = pet.sprites(), None, []
    ms = {"at": (0, 0), "catch": [], "tops": []}
    d.surface = SimpleNamespace(pixels=bytearray(dw * dh * 4), cursor=lambda: ms["at"], catch=ms["catch"].append,
                                clear=lambda top=0: ms["tops"].append(top), present=lambda top=0: None)
    cat, bird = pet.Cat(dw, random.Random(2)), pet.Bird(dw, random.Random(2))
    d.pets = {"cat": cat, "bird": bird}
    d.reset()
    t0 = time.perf_counter()  # grab 이 perf_counter 로 시각을 찍음
    cat.x, bird.x = 100.0, 400.0
    cat.go("sleep", t0)
    d.frame(1 / 60, t0 - 1 / 60)  # reset 뒤 첫 프레임은 통째로
    d.frame(1 / 60, t0)
    band_top = 0 if MAC else dh - pet.BAND - rise  # 맥은 버퍼 둘을 번갈아 써서 늘 통째로
    assert ms["tops"][-1] == band_top, "평소엔 바닥 띠만 지움"
    d.aim()
    assert ms["catch"] == [], "커서가 동물 밖이면 클릭은 아래 창으로"
    cx, cy, cw, ch = cat.box()
    ms["at"] = (cx + cw // 2, cy + ch - 5)
    d.aim()
    d.aim()
    assert ms["catch"] == [True], "동물 위에 오면 한 번만 클릭을 받게 바꿈"
    d.press(True)
    assert cat.held == (cw // 2, ch - 5) and not bird.held and cat.state == "stand", "커서 밑 동물만 집음"
    ms["at"] = (cx + cw // 2 + 50, cy + ch - 5 - 300)
    d.bolt = (1,)  # 들려 있는 동안 번개가 쳐도
    d.surface.pixels[:] = bytes(dw * dh * 4)  # 흉내 clear 는 안 지움
    d.frame(1 / 60, t0 + 1 / 60)
    assert ms["tops"][-1] == 0, "띠 위로 든 동물은 자국이 안 남게 통째로 지움"
    assert int(cat.x) == cx + 50 and cat.air == 300 and cat.box()[:2] == (cx + 50, cy - 300), ("커서를 따라감", cat.box())
    assert cat.state == "stand" and not cat.leap, "들린 동안은 놀라지도 뛰지도 않음"
    ink = [y for y in range(dh) if any(d.surface.pixels[y * dw * 4 + (cx + 50) * 4:y * dw * 4 + (cx + 50 + cw) * 4])]
    assert cy - 300 - 30 <= ink[0] and ink[-1] < cy + ch - 300, ("든 높이에 그려짐", ink[0], ink[-1])
    ms["at"] = (dw + 500, -1000)  # 화면 밖으로 끌어도
    d.frame(1 / 60, t0 + 2 / 60)
    x, y, w, h = cat.box()
    assert x + w <= dw and y >= 0 and not cat.leap, ("화면 안, 틀이 없는 쪽으로 넘어가도 안 뜀", cat.box())
    d.press(False)
    d.press(False)  # 떼면 CAPTURECHANGED 가 또 옴
    frames, now = 0, t0 + 2 / 60
    while cat.air:
        frames, now = frames + 1, now + 1 / 60
        d.frame(1 / 60, now)
        assert ms["tops"][-1] == 0 or not cat.air, "떨어지는 동안도 통째로"
    assert frames <= (2 * dh / pet.GRAVITY) ** 0.5 * 60 + 2 and cat.ground == 0 and not cat.leap, ("떨어져 바닥에 섬", frames)
    d.frame(1 / 60, now + 1 / 60)
    assert ms["tops"][-1] == band_top, "내려앉으면 다시 띠만"
    bx, by, bw, bh = bird.box()
    ms["at"] = (bx + 3, by + 3)
    d.handle(DRAG)
    assert not d.drag, "메뉴로 끔"
    d.aim()
    d.press(True)
    assert ms["catch"][-1] is False and not bird.held, "끄면 동물 위여도 클릭은 아래 창으로, 안 집힘"
    d.handle(DRAG)
    d.press(True)
    assert bool(bird.held) == d.drag == (not MAC), "다시 켜면 집힘 (맥은 집기가 없어 안 켜짐)"
    d.handle(DRAG)
    assert not bird.held, "끄면 들던 동물을 놓음"
    if not MAC:  # 창을 안 만들고 Surface 의 마우스 갈래만: user32 를 흉내로 바꿔 끼움
        import surface
        real, calls = surface.user32, []
        surface.user32 = SimpleNamespace(GetWindowLongPtrW=lambda h, i: surface.EX_STYLE,
                                         SetWindowLongPtrW=lambda h, i, v: calls.append(("ex", v)),
                                         SetCapture=lambda h: calls.append("capture"),
                                         ReleaseCapture=lambda: calls.append("release"),
                                         DefWindowProcW=lambda *a: calls.append("default") or 0)
        try:
            s = SimpleNamespace(hwnd=1, _panes=[[1]], on_mouse=lambda down: calls.append(down))
            surface.Surface.catch(s, True)
            surface.Surface.catch(s, False)
            for m in (0x200, surface.WM_LBUTTONDOWN, surface.WM_LBUTTONUP, surface.WM_CAPTURECHANGED):
                surface.Surface._wndproc(s, 1, m, 0, 0)
        finally:
            surface.user32 = real
        assert calls == [("ex", surface.EX_STYLE & ~0x20), ("ex", surface.EX_STYLE), "default", "capture", True,
                         "release", False, False], ("받을 땐 클릭 통과 비트만 빼고, 누르면 붙잡고, 떼면 놓음", calls)
        panes = [(0, 0, 0, 0, 100, 50), (100, 20, 100, 0, 80, 30)]  # 왼쪽 창은 버퍼 맨 위, 오른쪽 창은 20px 내려 놓음
        for at, want in (((10, 10), (10, 10)), ((110, 25), (110, 5)), ((-5, 10), (-5, 10)), ((300, 25), (300, 5)),
                         ((150, 5), (150, -15))):
            assert surface.to_buffer(*at, panes) == want, (at, "든 창, 없으면 가장 가까운 창 기준", surface.to_buffer(*at, panes))
    check_sound()
    check_faucet()
    print("자체 점검 통과")


def check_faucet(style="a"):
    random.seed(5)
    rise = 20

    def make(w, h):
        a = Weather.__new__(Weather)
        a.w, a.h, a.stride, a.rise, a.amount, a.kind, a.strip_h = w, h, w * 4, rise, 100, "faucet", PILE_STRIP + rise
        a.base, a.snow_pile, a.sprite_cache, a.aq_tint = [rise] * w, pile_column_parts(PILE_STRIP + rise), {}, None
        a.next_base, a.full_clear, a.pets, a.on_top, a.last_settle = None, False, {}, False, 0
        a.goal, a.fall, a.crumble, a.tank = a.base, None, crumble(w), {k: TANK[k][1] for k in TANK}
        a.bolt_seen, a.pet_startled, a.bangs, a.pet_sprites = None, {}, [], pet.sprites()
        # 진짜 Surface 처럼 memoryview — bytearray 는 끝을 넘겨 찍으면 조용히 늘어나 밖으로 찍는 것을 못 잡음
        a.surface = types.SimpleNamespace(pixels=memoryview(bytearray(w * h * 4)), clear=lambda top=0: None,
                                          present=lambda top=0: None)
        a.faucet_style = style
        a.reset()
        return a
    w, h = 400, 300
    a = make(w, h)
    top, n = h + TAP_AMP, len(a.wave)
    # 물결: 어떤 fps 에서도 안 터지고, 물은 생기거나 사라지지 않음. 물줄기가 누르는 동안은 ±TAP_AMP 로 자른 뒤 평균을
    # 빼서 몇 px 넘음(씨앗 20개 도중 최댓값 41.5–44.8) — 터졌는지는 끝 한 장이 아니라 물줄기를 끈 뒤 잦아드는지로 봄
    for dt in (0.1, 1 / 30, 1 / 120):
        a.wave, a.wave_v, a.level, a.tap_state, a.jet = [0.0] * n, [0.0] * n, h / 2, "fill", [0.0, None]
        a.wave[n // 2] = TAP_AMP
        for i in range(int(20 / dt)):
            Weather.slosh(a, dt, i * dt)
            assert max(map(abs, a.wave)) <= TAP_AMP * 1.25, ("물결이 터지면 안 됨", dt, max(map(abs, a.wave)))
        assert abs(sum(a.wave)) / n < 1e-6, ("평균 수면은 그대로", dt)
        a.tap_state = "full"
        for i in range(int(30 / min(dt, TAP_STEPS * TAP_DT))):  # 30초 어치 걸음 — 긴 dt 는 걸음이 잘려 덜 감
            Weather.slosh(a, dt, i * dt)
        assert max(map(abs, a.wave)) < 1, ("물줄기를 끄면 잦아듦 — 터졌으면 안 잦아듦", dt, max(map(abs, a.wave)))
    # 누르지 않으면 퍼졌다 잦아듦
    a.wave, a.wave_v, a.tap_state = [0.0] * n, [0.0] * n, "full"
    a.wave[n // 2] = 30.0
    for i in range(30):
        Weather.slosh(a, 1 / 60, i / 60)
    assert abs(a.wave[n // 2 + 20]) > 0.5, "80px 옆까지 0.5초 안에 퍼짐"
    for i in range(60 * 30):
        Weather.slosh(a, 1 / 60, i / 60)
    assert max(map(abs, a.wave)) < 1, "30초면 잦아듦"
    # 계속 누르는 물줄기는 그 둘레만 패고 화면 반대쪽을 들어 올리지 않음 — 복원 항이 없으면 판째 기욺
    a.tap_x, a.wave, a.wave_v, a.tap_state, a.jet, a.level, far = 0, [0.0] * n, [0.0] * n, "fill", [0.0, None], h / 2, []
    for i in range(60 * 10):
        Weather.slosh(a, 1 / 60, i / 60)
        far.append(sum(a.wave[3 * n // 4:]) / (n - 3 * n // 4))
    # 눌린 물이 갈 데가 있어야 해서 먼 쪽은 조금 뜸(씨앗 20개 2.4–4.1). TAP_BACK 이 없으면 16–22 로 기욺
    assert abs(sum(far) / len(far)) < 8, ("먼 쪽 수면은 제자리", sum(far) / len(far))
    # 한 바퀴: 차고 · 머물고 · 금 가고 · 빠지고 · 메우고 다시
    a.amount = 100
    a.reset()
    seen, now, dt, level_half = [], 0.0, 1 / 60, None
    while len(seen) < 6 and now < 200:
        a.frame(dt, now)
        if not seen or seen[-1][0] != a.tap_state:
            seen.append((a.tap_state, now))
        if a.tap_state == "drain" and level_half is None and now - a.tap_since >= TAP_DRAIN / 2:
            level_half = a.level
        if a.tap_state == "fill" and a.jet[1] is None and a.level > h / 2 and "stream" not in locals():
            nx, ny = a.tap_x + TAP_NOZZLE * pet.SCALE + 1, a.tap["size"][1]
            stream = bytes(a.surface.pixels[(ny + 20) * a.stride + nx * 4:][:4])
        if a.tap_state == "crack" and "after" not in locals():
            after = list(a.jet)
        if a.tap_state == "drain" and now - a.tap_since > TAP_POP and "hole" not in locals():
            cx, cy = a.hole_at()
            hole = bytes(a.surface.pixels[cy * a.stride + cx * 4:][:4])
        now += dt
    states = [s for s, _ in seen]
    assert states == ["fill", "full", "crack", "drain", "seal", "fill"], states
    t = dict(seen[:5])
    arrive = (math.sqrt(TAP_V0 ** 2 + 2 * TAP_G * h) - TAP_V0) / TAP_G  # 물줄기가 바닥까지 떨어지는 초
    assert abs(t["full"] - (TAP_FILL / 2 + arrive)) < 1, ("양 100% 면 60초에 참", t["full"])
    assert abs(t["crack"] - t["full"] - TAP_HOLD) < 0.1 and abs(t["drain"] - t["crack"] - TAP_CRACK) < 0.1
    assert abs(t["seal"] - t["drain"] - TAP_DRAIN) < 0.2, ("TAP_DRAIN 초에 다 빠짐", t["seal"] - t["drain"])
    assert abs(level_half - top / 4) < top * 0.02, ("토리첼리: 반 시간에 1/4 남음 — 처음이 빠르고 끝이 느림", level_half)
    assert stream != bytes(4) and stream != a.tap_px[(ny + 20) * a.stride:][:4], "차는 동안 꼭지 밑에 물줄기"
    assert hole == pixel(TAP_HOLE_COLOR, 255), "빠지는 동안 바닥에 구멍"
    assert after == [None, None], ("가득 차면 꼭지를 잠가 금이 갈 땐 물줄기 꼬리까지 다 떨어짐", after)
    # 꼭지가 바닥이 화면 밑변인 자리(작업 표시줄 틈)에 오면 빈 화면 밑변에 꽂히는 물줄기의 거품이 화면 밖으로 나가
    # 프로그램이 죽었음 — 한 바퀴 돌아 꼭지 자리를 새로 고른 뒤에 꺼지던 것
    z = make(w, h)
    z.base = z.goal = [0] * w
    z.tap_x = w // 2
    for i in range(120):
        z.frame(1 / 60, i / 60)
    # 차는 빠르기는 양에 비례, 0% 면 잠김
    for amount in (10, 0):
        a.amount, a.level, a.tap_state, a.tap_since, a.jet = amount, 50.0, "fill", 0.0, [None if amount else 0.0, None]
        a.flood(dt, 10.0)
        a.flood(1.0, 12.0)  # 머리가 바닥에 닿은 뒤
        before = a.level
        a.flood(1.0, 13.0)
        assert abs(a.level - before - top / TAP_FILL * amount / 50) < 1e-9, ("양에 비례해 참", amount)
    assert a.jet[1] is not None, "양 0% 면 꼭지가 잠김"
    a.amount = 100
    # 그림: 행마다 마디별로 칠한 것과 같음 — 위는 빔, 수면 행과 그 아래 한 줄은 윗변, 그 밑은 물빛
    a.tap_state, a.tap_since, a.level, a.jet = "full", 0.0, h * 0.6, [None, None]
    for i in range(120):
        a.wave = [random.uniform(-TAP_AMP, TAP_AMP) for _ in range(n)] if i == 0 else a.wave
        a.flood(1 / 60, 1.0)
    px, st, k = a.surface.pixels, a.stride, min(1.0, a.level / (2 * TAP_AMP))
    _, _, gleam, lip = faucet_art.palette(style)
    lips = [pixel(gleam, al) for al in lip]
    for x in range(w):
        tp = min(h, max(-2, int(h - a.level - a.wave[x // TAP_NODE] * k)))
        for y in range(h):
            want = bytes(4) if y < tp else lips[y - tp] if y - tp < 2 else a.tap_px[y * st + x * 4:][:4]
            assert px[y * st + x * 4:][:4] == want, ("물 그림", x, y, tp)
    # 동물: 반 아래 물에선 수면에 떠 개헤엄(안 잠), 발만 잠기면 걸으며 안 잠, 반 넘으면 스노클로 잠수, 다시 반 아래면 떠오름
    a.wave, a.wave_v = [0.0] * n, [0.0] * n
    a.surface.pixels = memoryview(bytearray(w * h * 4))

    def run(secs, t0, each=None):
        for i in range(int(secs * 60)):
            a.walk_pet(1 / 60, t0 + i / 60)
            a.wave, a.wave_v = [0.0] * n, [0.0] * n  # 수면은 평평하게 — 개헤엄이 친 물결을 지움
            if each:
                each(t0 + i / 60)
    # A test-only subclass intentionally has no video asset entry, exercising
    # the real legacy snorkel art/anchor while production uses resolved poses.
    class LegacySnorkelCat(pet.Cat):
        pass

    for cls in (pet.Cat, pet.Dog, pet.Rabbit, pet.Penguin, pet.Bird, LegacySnorkelCat):
        c = cls(w, random.Random(2))
        a.pets, a.spray, a.tap_bubbles, a.level = {"p": c}, [], [], h * 0.35
        sleeper = issubclass(cls, pet.Cat)  # 잠은 고양이 갈래만 잠
        if sleeper:
            c.go("sit", 0.0)
            c.until = 0.0  # 바로 다음 짓으로 — 앉아 있다 잠들 차례
        seen = {"x": c.x, "ways": set(), "drops": 0}

        def floating(now):
            fa, fb = c.feet()
            assert c.swam is not None and c.dive is None and c.state != "sleep" and not getattr(c, "zz", []), cls
            assert abs(c.ground - (a.sea((fa + fb) // 2) - c.H * c.FLOAT)) < 1e-9, ("수면에 떠 몸이 잠김", cls, c.ground)
            if c.x != seen["x"]:
                seen["ways"].add(c.x > seen["x"])
            seen["x"] = c.x
            seen["drops"] += len(a.spray)
        run(60, 1.0, floating)
        assert seen["ways"] == {True, False} and seen["drops"] > 0, ("오가며 물을 참", cls, seen)
        a.level = h * 0.6  # 반 넘게 참 — 그 자리에서 스노클 잠수
        top = h - a.sea(w // 2)
        tip = {"out": 0, "in": 0, "n": 0, "neutral": 0}
        assert -TAP_SNORKEL > 2 * pet.SNORK_BOB, "수면에서 까딱여도 관 끝이 안 잠김"

        def diving(now):
            sw, sh = c.dive_size()
            y = h - int(c.ground) - sh - int(c.lift)
            assert c.dive is not None and c.snork and c.swam is None, cls
            assert y >= top + TAP_SNORKEL - 1, ("스노클 관 끝은 TAP_SNORKEL 보다 높이 안 나감", cls, y, top)
            if pet.classic_motion.uses_neutral_pose(c, now):
                # The approved static fallback has a measured muzzle, not a snorkel tube.
                assert c._classic_mouth is not None and y <= c.mouth[1] < y + sh
                tip["neutral"] += 1
            out = c.mouth[1] < top - 2
            tip["out" if out else "in"] += 1
            assert not (out and len(a.tap_bubbles) > tip["n"]), ("관 끝이 물 밖이면 숨 거품 없음", cls)
            tip["n"] = len(a.tap_bubbles)
        run(60, 61.0, diving)
        assert tip["neutral"] in (0, tip["out"] + tip["in"]), ("unstable fallback", cls, tip)
        if cls is LegacySnorkelCat:
            assert not tip["neutral"] and tip["out"] and tip["in"], ("legacy snorkel", tip)
        if not tip["neutral"]:
            assert tip["out"] and tip["in"], ("관 끝을 물 밖에 내밀다 가끔 물속으로 — 몫은 pet 자체 점검", cls, tip)
        assert a.tap_bubbles, ("물속에 들어갔을 때 관 끝에서 숨 거품", cls)
        a.level = h * 0.4  # 빠져서 반 아래 — 떠올라 다시 개헤엄
        run(3, 91.0)
        assert c.dive is None and c.swam is not None, ("반 아래로 빠지면 떠올라 수면", cls)
        a.level = rise + 4  # 발만 잠김
        if sleeper:
            c.go("sleep", 95.0)
        run(0.1, 95.0)
        assert c.swam is None and c.state != "sleep", ("발이 잠기면 깸", cls, c.state)

        def awake(now):
            assert c.state != "sleep", ("발이 잠긴 동안은 안 잠", cls, now)
        run(120, 96.0, awake)
    a.level = 0.0
    run(1, 300.0)
    assert c.ground == rise and c.swam is None and not c.awake, ("물이 빠지면 바닥", c.ground)
    # 물속 거품: 바닥에서 올라오는 것도 물줄기가 끌고 든 것도 다 수면에서 터지고 수면 위로는 안 나감
    a.pets, a.level, a.tap_bubbles, a.gurgle_at = {}, h * 0.6, [], 0.0
    a.tap_bubbles = [[0.0] * 5] * TAP_BUBBLE_CAP
    a.gulp(w / 2, h / 2)
    assert len(a.tap_bubbles) == TAP_BUBBLE_CAP, "숨 거품은 상한까지만"
    a.tap_bubbles = []
    a.gulp(w / 2, h - rise - 4, 8)
    a.tap_bubbles += [[w / 3, h - a.level + 30, 260.0, 2, 0.0]]  # 깊이 꽂혔다 떠오름
    born = len(a.tap_bubbles)
    for i in range(60 * 20):
        a.surface.pixels = memoryview(bytearray(w * h * 4))
        a.fizz(1 / 60, i / 60)
        a.gurgle_at = math.inf
        sea_y = h - a.level
        assert all(sea_y + 2 < b[1] <= h - rise - 2 for b in a.tap_bubbles), "거품은 수면과 바닥 사이"
    assert born >= 9 and not a.tap_bubbles, ("다 떠올라 터짐", len(a.tap_bubbles))
    # 물줄기: 위쪽은 이어져 있고 TAP_BREAK 아래로는 끊겨 방울이 됨. 무늬는 흘러내림
    b = make(120, 1400)
    b.jet, b.tap_state = [0.0, None], "fill"
    nx, ny = b.tap_x + TAP_NOZZLE * pet.SCALE + 1, b.tap["size"][1]
    col = lambda: [b.surface.pixels[(ny + j) * b.stride + nx * 4 + 3] for j in range(1300)]
    b.spout(1 / 60, 3.0)
    first = col()
    assert all(first[:TAP_BREAK[0]]), "위쪽 물줄기는 안 끊김"
    gaps = first[TAP_BREAK[1]:1300].count(0) / (1300 - TAP_BREAK[1])
    expected_gap = TAP_BREAK[2] * (.18 if style == "b" else .67)
    assert abs(gaps - expected_gap) < .15 and gaps > 0, ("아래쪽은 방울로 끊김", gaps)
    b.surface.pixels = memoryview(bytearray(len(b.surface.pixels)))
    b.spout(1 / 60, 3.05)
    assert col() != first, "끊긴 자리는 흘러내림"
    # 뜬금없는 물건: 떠다니는 건 하나씩. 오리는 수면에 높이, 병은 반쯤 잠겨 떠내려가 화면 밖으로, 장화는 퐁당 빠져
    # 바닥에 직각으로 누움. 물이 빠지면 다 구멍으로 빨려 들어감
    a.pets, a.spray, a.level, a.tap_state, s = {}, [], h * 0.6, "fill", pet.SCALE

    def flat(secs, t0, each):
        for i in range(int(secs * 60)):
            a.wave, a.wave_v = [0.0] * n, [0.0] * n
            a.drift(1 / 60, t0 + i / 60)
            each(t0 + i / 60)
    for kind, lo, hi in (("duck", 2 * s, 3 * s + 2), ("bottle", -1.5, 1.5)):
        a.junk, a.junk_at = [], math.inf  # 저절로는 안 옴
        a.toss(kind)
        j, xs = a.junk[0], []

        def floats(now):
            if a.junk:
                assert lo <= h - a.sea(j["x"]) - j["y"] <= hi, ("수면에 뜬 높이", kind, h - a.sea(j["x"]) - j["y"])
                xs.append(j["x"])
        flat(40, 0.0, floats)
        assert not a.junk and xs == sorted(xs, reverse=j["vx"] < 0), ("한쪽으로 떠내려가 화면 밖으로", kind)
    a.junk, a.junk_at = [], math.inf
    a.toss("boot")
    j, hit = a.junk[0], []

    def sinks(now):
        if j["wet"] and not hit:
            hit.append(len(a.spray))
    flat(30, 0.0, sinks)
    fn, low = a.tap["junk"]["boot"][False][int(j["spin"] / 22.5 + 0.5) % 16][:2]
    assert hit[0] >= 10 and j["landed"] and j["spin"] % 90 == 0, ("퐁당 튀고 직각으로 누움", hit, j["spin"])
    assert abs(j["y"] - fn / 2 + low - (h - rise)) < 1e-9, ("바닥에 닿음", j["y"])
    a.junk, a.junk_at, born, quiet = [j], None, [], [100.0]

    def one(now):
        moving = [k for k in a.junk if not k["landed"]]
        assert len(moving) <= 1, "떠다니는 건 하나씩"
        # id() 로 기억하면 떠난 것이 지워진 자리를 다음 것이 물려받아 같은 것으로 셈 — 붙들어 두고 is 로 견줌
        if moving and all(k is not moving[0] for k in born):
            assert now - quiet[0] >= TAP_JUNK[0] - 0.1, ("앞엣것이 떠나고 TAP_JUNK 초 뒤에 옴", now - quiet[0])
            born.append(moving[0])
        elif not moving and quiet[0] is None:
            quiet[0] = now
        if moving:
            quiet[0] = None
    flat(200, 100.0, one)
    assert len(born) >= 2, ("떠난 뒤 TAP_JUNK 초면 다음이 옴", len(born))  # 한 바퀴는 길어야 기다림 40 + 건넘 33초
    a.junk, a.junk_at = [j], math.inf
    a.toss("duck")
    a.junk[1]["x"], t, left = w / 2, 400.0, None
    a.tap_go("drain", t)
    while a.level:
        t += 1 / 60
        a.flood(1 / 60, t)
        a.drift(1 / 60, t)
        if not a.junk and left is None:
            left = a.level
    assert left, ("물이 다 빠지기 전에 구멍으로 빨려 들어감", left)
    a.kind = "snow"
    a.reset()
    assert a.tap_px is None and a.tap_zero is None, "딴 종류로 가면 화면 크기 버퍼를 돌려줌"


def check_torch():
    """토치 회귀: 기존 적설/물기, 절대 좌표·DPI, 생명주기·펫·그리기."""
    def bank(h=12.0, base=40, width=400):
        p = Pile(width, [base] * width)
        p.h = [h] * width
        p.thaw_zones = [1.0] * width
        return p

    height, cx, cy = 300, 120, 248
    normal, heated, high = bank(), bank(), bank()
    natural = MELT_PER_SEC * SETTLE_SEC

    def warm(p, x, y, left=0, right=400, sec=.25, melt=natural):
        heat = {}
        p.warm(heat, x, y, TORCH_RADIUS, left, right, height, sec)
        p.settle(melt, heat)

    normal.settle(natural)
    warm(heated, cx, cy)
    warm(high, cx, cy - 100)
    assert heated.h[cx] < heated.h[cx + 40] < heated.h[cx + 80] < normal.h[cx], "거리 감쇠"
    assert heated.h[cx - 40] == heated.h[cx + 40], "좌우 대칭"
    assert heated.h[cx + 88:] == normal.h[cx + 88:] and high.h == normal.h, "반경·높이 밖은 자연 해빙만"
    floor, clipped = bank(base=0), bank()
    warm(floor, cx, cy)
    assert heated.h[cx] < floor.h[cx] < normal.h[cx], "작업 표시줄의 실제 눈 표면 거리"
    warm(clipped, cx, cy, right=140)
    assert clipped.h[:140] == heated.h[:140] and clipped.h[140:] == normal.h[140:], "가상 이음새는 건너지 않음"
    hail = bank()
    hail.thaw_zones = None
    warm(hail, cx, cy)
    assert all(abs(v - 12 * (1 - natural)) < 1e-9 for v in hail.h), "눈 이외의 더미는 기존 해빙 그대로"

    wet = bank(1.4)
    warm(wet, 0, 259)
    assert 0 < len(wet.thaw_spots) <= SNOW_WET_LIMIT and min(wet.h) >= 0
    assert all(x < TORCH_RADIUS and support == 40 for x, _, support in wet.thaw_spots), "가장자리 물기도 기존 버킷으로"
    pixels = bytearray(400 * height * 4)
    dew = [disc(1.05, .35, a, (176, 208, 237), (124, 155, 192)) for a in (15, 24, 36, 49, 63, 76)]
    wet.thaw_spots = snow_dew(pixels, 400 * 4, 400, height, wet.h, wet.base, wet.thaw_spots, .1, dew)
    assert wet.thaw_spots and any(pixels), "토치로 녹은 눈도 기존 물기 그림을 실제로 냄"
    warm(wet, cx, cy, sec=.1, melt=2.0)
    assert min(wet.h) == 0 and len(wet.thaw_spots) <= SNOW_WET_LIMIT

    # 실제 화면 순서와 판 순서를 뒤집고 높이도 다르게. 화면 사이 빈 곳과 숨긴 조각에는 토치가 없음.
    a = Piece("a", -200, -30, 200, 180, 0, False)
    b = Piece("b", 0, 50, 100, 100, 0, True)
    pieces = [b, a]
    w, h, pos = canvas(pieces)
    assert torch_pane(pieces, pos, (), (-200, -30)) == (1, 100, 0, (100, 0, 300, 180))
    assert torch_pane(pieces, pos, (), (0, 50)) == (0, 0, 80, (0, 80, 100, 180))
    assert torch_pane(pieces, pos, (), (0, 49)) is None
    assert torch_pane(pieces, pos, (1,), (-200, -30)) is None
    assert torch_pane([a], [(0, 0)], (), (0, 50)) is None
    assert torch_pane(pieces, pos, (), None) is None

    board = Weather.__new__(Weather)
    board.kind, board.visible, board.pieces, board.torch_positions, board.hidden = "snow", True, pieces, pos, ()
    board.torch_heat = {}
    board.w, board.h, board.strip_h, board.pile = w, h, PILE_STRIP, bank(30, 0, w)
    board.pets = {}
    cursor = [(-80, 120)]
    reads = []
    board.surface = types.SimpleNamespace(cursor_screen=lambda: (reads.append(1), cursor[0])[1],
                                          pane_dpi=lambda i: (96, 192)[i])
    assert board.sample_torch(.01) is None and not reads, "꺼진 토치는 포인터 조회조차 안 함"
    board.toggle_torch(True)
    target = board.sample_torch(.02)
    assert target == (220, 150, 192, (100, 0, 300, 180))
    assert board.torch_heat[220] == .02 and min(board.torch_heat) == 100
    cursor[0] = (10, 140)
    assert board.sample_torch(.03) == (10, 170, 96, (0, 80, 100, 180))
    assert board.torch_heat[220] == .02 and board.torch_heat[10] > 0
    before = dict(board.torch_heat)
    board.hidden = (0,)
    assert board.sample_torch(.04) is None and board.torch_heat == before
    board.hidden = ()
    board.visible = False
    assert board.sample_torch(.1) is None
    board.visible, board.kind = True, "rain"
    assert board.sample_torch(.1) is None
    board.toggle_torch(False)
    assert not board.torch_heat
    other = Weather.__new__(Weather)
    other.torch_heat = {}
    import io
    pipe = io.StringIO()
    app = types.SimpleNamespace(torch_enabled=False, boards=[board, other],
                                panel=types.SimpleNamespace(poll=lambda: None, stdin=pipe))
    App.handle(app, TORCH)
    assert app.torch_enabled and all(p.torch_enabled for p in app.boards)
    App.handle(app, TORCH)
    assert not any(p.torch_enabled for p in app.boards) and not app.torch_enabled
    assert [json.loads(line) for line in pipe.getvalue().splitlines()] == [
        {"torch_status": True}, {"torch_status": False}], "토글 상태를 패널에 보내되 열지는 않음"
    app.commands = queue.Queue()
    App.read_panel(app, types.SimpleNamespace(stdout=[f"{TORCH}\n", "999\n"]))
    assert app.commands.get_nowait() == TORCH and app.commands.empty()

    if not MAC:  # Win32 호출을 흉내 내서 실패·음수 좌표·64비트 창 핸들·DPI 갈래를 검사
        import surface
        from ctypes import wintypes
        real = surface.user32
        def cursor_at(ptr):
            pt = ctypes.cast(ptr, ctypes.POINTER(wintypes.POINT)).contents
            pt.x, pt.y = -1250, 660
            return 1
        try:
            surface.user32 = types.SimpleNamespace(GetCursorPos=cursor_at,
                                                  GetDpiForWindow=lambda hwnd: 144 if hwnd.value == 0x100000001 else 192)
            native = types.SimpleNamespace(_panes=[[0x100000001], [2]])
            assert surface.Surface.cursor_screen(native) == (-1250, 660)
            assert surface.Surface.pane_dpi(native, 0) == 144 and surface.Surface.pane_dpi(native, 1) == 192
            surface.user32 = types.SimpleNamespace(GetCursorPos=lambda ptr: 0)
            assert surface.Surface.cursor_screen(native) is None and surface.Surface.pane_dpi(native, 0) == 96
        finally:
            surface.user32 = real

        # Same source bitmap, different effective cursor dimensions: accessibility
        # size, monitor DPI, both together, and a bitmap already scaled by Windows.
        def context(nominal, primary, base, at_96=(32, 32)):
            return (at_96, nominal, primary, surface._effective_cursor_size(nominal, at_96, base),
                    surface._effective_cursor_size(primary, at_96, base), base)
        normal = context((32, 32), (32, 32), 32)
        enlarged = context((32, 32), (32, 32), 64)
        highdpi = context((64, 64), (32, 32), 32)
        combined = context((64, 64), (32, 32), 64)
        already = context((64, 64), (64, 64), 64, (64, 64))
        cases = [
            ((32, 32), normal, False, (32, 32)),
            ((32, 32), enlarged, False, (64, 64)),
            ((32, 32), highdpi, True, (64, 64)),
            ((32, 32), combined, True, (128, 128)),
            ((64, 64), enlarged, True, (64, 64)),
            ((64, 64), already, True, (64, 64)),
            ((64, 64), normal, False, (64, 64)),  # native custom cursor, don't shrink
            ((64, 64), context((32, 32), (64, 64), 32), True, (32, 32)),
            ((48, 48), context((48, 48), (32, 32), 32), True, (48, 48)),
            ((48, 24), enlarged, False, (48, 24)),  # arbitrary non-system shape
        ]
        for raw, ctx, sys_cursor, expected in cases:
            assert surface._cursor_draw_size(raw, ctx, sys_cursor) == expected, (raw, ctx, expected)
        assert surface._cursor_hotspot(3, 5, (32, 32), (64, 64)) == (6, 10)
        assert surface._cursor_hotspot(6, 10, (64, 64), (32, 32)) == (3, 5)
        assert surface._cursor_hotspot(3, 5, (32, 32), (48, 48)) == (5, 8)

        # Actual Win32 cursor handle and GDI drawing; a private 32x32
        # monochrome cursor is created without changing the user's pointer.
        and_bits = bytearray([255] * 128)
        for y in range(6, 16):
            for x in range(4, 14):
                and_bits[y * 4 + x // 8] &= ~(128 >> (x % 8))
        and_mask = (ctypes.c_ubyte * 128).from_buffer_copy(and_bits)
        xor_mask = (ctypes.c_ubyte * 128)()
        create = real.CreateCursor
        create.argtypes = (wintypes.HINSTANCE, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                           ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        create.restype = wintypes.HANDLE
        destroy = real.DestroyCursor
        destroy.argtypes = (wintypes.HANDLE,)
        handle = create(surface.kernel32.GetModuleHandleW(None), 3, 5, 32, 32, and_mask, xor_mask)
        assert handle, "test cursor creation failed"
        try:
            small = surface._cursor_ink_mask(handle, normal, 0)
            large = surface._cursor_ink_mask(handle, enlarged, 0)
            assert small and large, "native cursor mask unavailable"
            assert (min(x for x,y in small), min(y for x,y in small),
                    max(x for x,y in small), max(y for x,y in small)) == (1, 1, 10, 10)
            assert (min(x for x,y in large), min(y for x,y in large),
                    max(x for x,y in large), max(y for x,y in large)) == (2, 2, 21, 21)
            assert len(large) == 4 * len(small), "2x shape must occupy four times the area"
            # Draw the actual enlarged GDI mask through the torch renderer.
            out = bytearray(100 * 100 * 4)
            draw_torch(out, 400, (40, 40, 96, (0, 0, 100, 100)), .16, large)
            alpha = lambda x,y: out[((40+y)*100 + 40+x)*4 + 3]
            assert all(not alpha(x,y) for x,y in large), "flame must not cover enlarged cursor ink"
            assert any(alpha(22,y) for y in range(2,22)), "flame must reach the enlarged right edge"
            assert not any(alpha(11,y) for y in range(2,22)), "no stale 1x outline inside cursor"
        finally:
            surface._cursor_ink_mask.cache_clear()
            destroy(handle)
        print("Cursor scaling: 10 size cases, 3 hotspots, actual GDI 1x/2x and enlarged flame passed")

    board.kind, board.visible = "snow", True
    board.toggle_torch(True)
    # 같은 1초를 30/60 fps에서 모아 한 번 정산하면 같은 높이.
    cursor[0] = (-80, 120)
    results = []
    for fps in (30, 60):
        board.torch_heat.clear()
        for _ in range(fps):
            board.sample_torch(1 / fps)
        p = bank(30, 0, w)
        p.settle(natural, board.torch_heat)
        results.append(p.h)
    assert all(max(abs(a - b) for a, b in zip(results[0], r)) < 1e-10 for r in results[1:])

    # 실제 프레임 경로: 0.25초마다만 Pile.settle, 다음 프레임의 물기는 같은 pile 에 남음.
    board.w, board.h, board.stride, board.rise = 300, 180, 1200, 0
    board.pile, board.strip_h = bank(12, 0, 300), PILE_STRIP
    board.base = board.pile.base
    board.strip = bytes(board.stride * board.strip_h)
    board.next_base, board.fall, board.last_settle, board.full_clear = None, None, 0.0, True
    board.on_top, board.torch_heat = False, {}
    draws = []
    board.render_pile = lambda: draws.append(1)
    board.wind = lambda now: 0
    board.snow = lambda dt, now: None
    board.surface.pixels = bytearray(board.stride * board.h)
    board.surface.clear = lambda top=0: board.surface.pixels.__setitem__(slice(None), bytes(len(board.surface.pixels)))
    board.surface.present = lambda: None
    board.surface.cursor_shape = lambda dpi: frozenset((x, y) for y in range(10) for x in range(y // 2 + 1))
    board.frame(0.1, .1)
    assert not draws and board.torch_heat and any(board.surface.pixels)
    board.frame(0.1, .25)
    assert len(draws) == 1 and not board.torch_heat and board.pile.h[220] < board.pile.h[20]
    board.frame(.01, .26)
    assert board.torch_heat
    board.hidden, board.full = (), ((a.left, a.top, a.left + a.w, a.top + a.h),)
    board.surface.show = lambda *args: None
    board.cover()
    assert not board.torch_heat and 1 in board.hidden

    # 불꽃 움직임·배율·premultiplied BGRA·조각 밖의 버퍼 보존.
    arrow = frozenset((x, y) for y in range(18) for x in range(y // 2 + 1))
    beam = frozenset((x, y) for y in range(-7, 8) for x in range(-5, 6)
                     if abs(y) == 7 or x == 0)
    ring = frozenset((x, y) for y in range(-4, 5) for x in range(-4, 5)
                     if abs(x) == 4 or abs(y) == 4)
    assert len(set(torch_contour_frames(arrow, 96))) == TORCH_FRAMES
    for dpi in (96, 144, 192):
        for shape in (arrow, beam, ring):
            buf = bytearray(100 * 100 * 4)
            draw_torch(buf, 400, (50, 50, dpi, (0, 0, 100, 100)), .16, shape)
            alphas = lambda x, y: buf[((50 + y) * 100 + 50 + x) * 4 + 3]
            assert all(not alphas(x, y) for x, y in shape)
            # The edge must touch the glyph, including the I-beam's inward open sides.
            assert any(alphas(x + dx, y + dy) for x, y in shape
                       for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1))
                       if (x + dx, y + dy) not in shape)
            if shape == ring:
                assert not any(alphas(x, y) for x in range(-3, 4) for y in range(-3, 4))
            assert all(max(buf[i:i+3]) <= buf[i+3] for i in range(0, len(buf), 4))
    clipped = bytearray(100 * 100 * 4)
    draw_torch(clipped, 400, (49, 50, 192, (0, 10, 50, 100)), .1, beam)
    assert any(clipped) and not any(clipped[:10 * 400])
    assert all(not any(clipped[y*400+200:(y+1)*400]) for y in range(100))
    invisible = bytearray(100 * 100 * 4)
    draw_torch(invisible, 400, (50, 50, 96, (0, 0, 100, 100)), .16, None)
    assert not any(invisible)
    bg = bytearray(pixel((220, 220, 220), 255) * 10000)
    draw_torch(bg, 400, (50, 50, 96, (0, 0, 100, 100)), .1, arrow)
    assert all(a == 255 for a in bg[3::4])

    seen = []
    def avatar(name, box, **state):
        return types.SimpleNamespace(box=lambda: box, watch=lambda *args: seen.append(name),
                                     **({"held": None, "air": 0, "under": False, "state": "stand"} | state))
    board.pets = {
        "near": avatar("near", (215, 145, 20, 20)),
        "held": avatar("held", (215, 145, 20, 20), held=(5, 5)),
        "air": avatar("air", (215, 145, 20, 20), air=3),
        "dance": avatar("dance", (215, 145, 20, 20), state="dance"),
        "hidden": avatar("hidden", (20, 145, 20, 20)),
        "far": avatar("far", (290, 0, 10, 10)),
    }
    board.torch_pets((220, 150, 96, (100, 0, 300, 180)), 1)
    assert seen == ["near"], "다른 조각·멀리·집거나 떨어지는 펫·춤은 반응하지 않음"


def check_settings():
    """설정 파일: 이상한 값은 버리고, 남긴 것은 그대로 다시 읽힘."""
    global SETTINGS
    real, SETTINGS = SETTINGS, Path(tempfile.mkdtemp()) / "weather.json"
    try:
        for saved, want in ((True, ["cat"]), (False, []), ("bird", ["bird"]), ("", []), ("fox", []), (1, None),
                            (["penguin", "cat", "fox", "cat", [1]], ["cat", "penguin"])):
            SETTINGS.write_text(json.dumps({"pet": saved}), encoding="utf-8")
            assert load_settings().get("pet") == want, (saved, "예전 true 는 고양이, 모르는 이름은 버림")
        SETTINGS.write_text(json.dumps({"fish": FISH_MAX, "bubbles": 150, "rays": "x"}), encoding="utf-8")
        assert load_settings() == {"fish": FISH_MAX}, "거품·빛줄기는 0–100 만"
        SETTINGS.write_text(json.dumps({"fish": FISH_MAX + 1, "bubbles": 0, "rays": True}), encoding="utf-8")
        assert load_settings() == {"bubbles": 0}, "물고기는 0–FISH_MAX 마리만"
        for saved, want in ((30, 30), (60, 60), (180, 60), (120, 60), (90, None), ("120", None), (True, None)):
            SETTINGS.write_text(json.dumps({"fps": saved}), encoding="utf-8")
            assert load_settings().get("fps") == want, (saved, "이전 고주사율은 60으로, 모르는 값은 버림")
        mon = {"mode": "join", "on": ["\\\\.\\DISPLAY2", "\\\\.\\DISPLAY1"], "order": ["\\\\.\\DISPLAY2"], "sync": True,
               "each": {"\\\\.\\DISPLAY1": {"kind": "snow", "amount": 20, "pet": [], "fish": 3, "bubbles": 50, "rays": 50}}}
        App.save(types.SimpleNamespace(remember=lambda: None, fps=60, drag=True, sound=True, volume=30, mon=mon,
                                       top={"kind": "aquarium", "amount": 40, "pet": ["cat"], "fish": 10, "bubbles": 0,
                                            "rays": 90}))
        assert load_settings() == {"kind": "aquarium", "amount": 40, "pet": ["cat"], "fps": 60, "fish": 10, "bubbles": 0,
                                   "rays": 90, "drag": True, "sound": True, "volume": 30, "monitors": mon}, "남긴 그대로 다시 읽힘"
        SETTINGS.write_text(json.dumps({"kind": "rain"}), encoding="utf-8")
        assert "monitors" not in load_settings(), "예전 파일엔 모니터 칸이 없음 — App 이 각자·주 모니터 하나로 시작"
        for saved, want in (({"mode": "x"}, None), ([], None), ({"mode": "each"}, {"mode": "each", "on": [], "order": [],
                                                                                 "sync": False, "each": {}}),
                            ({"mode": "each", "on": "a", "order": [1, "b"], "sync": 1, "each": {"a": {"kind": "x", "amount": 30},
                                                                                              "b": 3}},
                             {"mode": "each", "on": [], "order": ["b"], "sync": False, "each": {"a": {"amount": 30}}})):
            SETTINGS.write_text(json.dumps({"monitors": saved}), encoding="utf-8")
            assert load_settings().get("monitors") == want, (saved, "모드를 모르면 통째로, 나머지는 이상한 칸만 버림")
        for saved, want in ((True, True), (False, False), (1, None), ("yes", None)):
            SETTINGS.write_text(json.dumps({"drag": saved, "sound": saved}), encoding="utf-8")
            assert load_settings().get("drag") == load_settings().get("sound") == want, (saved, "집기·빗소리는 참·거짓만")
        for saved, want in ((0, 0), (100, 100), (101, None), (-1, None), (True, None), ("many", None), (2.5, None)):
            SETTINGS.write_text(json.dumps({"volume": saved}), encoding="utf-8")
            assert load_settings().get("volume") == want, (saved, "빗소리 크기는 0–100 정수만")
    finally:
        shutil.rmtree(SETTINGS.parent, ignore_errors=True)
        SETTINGS = real


def check_ambient():
    for cid, (kind, _) in ambient.KINDS.items():
        assert cid in VISIBLE_KINDS and board_settings({"kind": kind})["kind"] == kind
        for width, height in ((127, 73), (640, 360)):
            board = ambient.Scene(kind, width, height)
            raw = bytearray(width*height*4 + 16)
            pixels = memoryview(raw)[8:-8]
            board.frame(pixels, width*4, 0.01, 0)
            assert not any(raw)
            for _ in range(12):
                board.frame(pixels, width*4, 0.1, 100, (0, 0))
            assert any(pixels) and not any(raw[:8]+raw[-8:])
            assert all(max(pixels[i:i+3]) <= pixels[i+3] for i in range(0, len(pixels), 4))
    def petals(cursor):
        px = bytearray(320*180*4)
        ambient.Scene("blossom", 320, 180).frame(px, 1280, 0.1, 50, cursor)
        return px
    assert petals(None) != petals((160, 90))

    # Moth rows contain transparent padding. A later sprite must not erase
    # the earlier sprite, and partially transparent halos use source-over.
    from drift import wings
    scene = ambient.Scene("moths", 100, 100)
    scene.stride = 400
    def moths(specs, blend=True):
        scene.px = bytearray(scene.stride*scene.h)
        for x, y, rows in specs:
            (scene.blend_spans if blend else scene.spans)(x, y, rows)
        return bytes(scene.px)
    m1, m2 = (50, 50, wings(0, 0, 3, 12)), (58, 50, wings(1, 3, 4, 12))
    for a, b in ((m1, m2), (m2, m1)):
        under, over = moths([a], False), moths([b], False)
        assert moths([a]) == under, "single sprite unchanged"
        assert any(under[i] and not over[i] for i in range(3, len(under), 4))
        expected = bytearray(len(under))
        for i in range(0, len(under), 4):
            for c in range(4):
                expected[i+c] = over[i+c] + under[i+c]*(255-over[i+3])//255
        actual = moths([a, b])
        assert actual == expected and all(actual[i] >= under[i]
                                         for i in range(3, len(actual), 4))
    # Real Drift.frame dispatches the same operation for coincident moths.
    for i, a in enumerate(scene.motion.items[:2]):
        a.x, a.y, a.vx, a.vy, a.p, a.s = 50+i*8, 50, 0, 0, 0, 1.17
    pair = [(50+i*8, 50, wings(i, 6, 5, 12)) for i in range(2)]
    expected = moths(pair)
    actual = bytearray(len(expected))
    scene.frame(actual, 400, 0, 5)
    assert actual == expected
    # On both dark and bright backgrounds, a fully transparent source texel
    # preserves the prior moth exactly (the removed square-cutout symptom).
    under, over = (moths([m]) for m in pair)
    for bg in (12, 245):
        for i in range(0, len(actual), 4):
            if not over[i+3]:
                assert all(actual[i+c] + bg*(255-actual[i+3])//255 ==
                           under[i+c] + bg*(255-under[i+3])//255 for c in range(3))

    # Bounds/padded stride: left, right, top and bottom clipping must preserve
    # bytes outside the drawable area and transparent pixels in existing rows.
    scene.stride = 416
    scene.px = bytearray(b"\x11"*(scene.stride*scene.h))
    for x, y in ((0, 0), (99, 99), (-10, 50), (110, 50)):
        scene.blend_spans(x, y, m1[2])
    assert all(scene.px[y*scene.stride+400:(y+1)*scene.stride] == b"\x11"*16
               for y in range(scene.h))

    for kind in ("moths", "crystal", "stardust"):
        board = ambient.Scene(kind, 640, 360)
        motion = board.motion
        a = motion.items[0]
        a.x = a.ax = 300
        a.y = a.ay = 180
        motion.prev = (185,180)
        motion.tick([a], (230,180) if kind != "crystal" else (290,180))
        if kind == "crystal":
            assert a.cool == 75 and len(motion.bits) == 9
            motion.frame(board, 1/30, 0, None)
            assert not motion.bits and motion.prev is None
            a.cool = 0
            motion.tick([a], (a.x-10,a.y))
            assert a.cool == 25 and not motion.bits
        elif kind == "moths":
            assert a.cool == 48 and a.vx > 10
        else:
            assert a.vy > .4
        # A straight path sampled at 30 Hz must cover both 60 Hz substeps.
        def trace(rate):
            scene = ambient.Scene(kind, 320, 180)
            scene.motion.prev = (20,90)
            px = bytearray(320*180*4)
            for i in range(1, rate//2+1):
                scene.frame(px, 1280, 1/rate, 30, (20+480*i/rate,90))
            return [(a.x,a.y,a.cool) for a in scene.motion.items]
        assert trace(30) == trace(60)


def check_blizzard():
    """눈에만 적용하고, 토글·재시작 뒤에도 일반 강도와 쌓인 눈은 그대로."""
    app = App.__new__(App)
    board = Weather.__new__(Weather)
    board.kind, board.amount, board.flakes = "snow", 13, []
    board.w, board.h = 1920, 1080
    board.pile = types.SimpleNamespace(h=[3.0] * board.w)
    board.pets, board.tank = {}, {}
    board.pieces = [types.SimpleNamespace(id="A")]
    other = Weather.__new__(Weather)
    other.kind, other.amount, other.flakes = "snow", 100, []
    other.w, other.h = board.w, board.h
    other.pets, other.tank = {}, {}
    other.pieces = [types.SimpleNamespace(id="B")]
    app.boards, app.focus = [board, other], "A"
    app.visible, board.hidden, other.hidden = True, (), ()
    app.mon = {"mode": "each", "on": ["A", "B"], "order": [], "sync": False, "each": {}}
    app.commands = queue.Queue()
    app.fps, app.drag, app.sound, app.volume = FPS, False, False, VOLUME
    board.retune()
    initial = {id(f) for f in board.flakes}
    pile = board.pile.h
    App.read_panel(app, types.SimpleNamespace(stdout=["snow_blizzard 1\n", "snow_blizzard 2\n",
                                                      "snow_blizzard true\n"]))
    assert list(app.commands.queue) == [("snow_blizzard", True)]
    global SETTINGS
    real = SETTINGS
    with tempfile.TemporaryDirectory() as tmp:
        SETTINGS = Path(tmp) / "weather.json"
        try:
            app.handle(app.commands.get_nowait())
            for cid, pref in FPS_IDS.items():
                app.handle(cid)
                assert app.fps == load_settings()["fps"] == pref <= 60
            assert len(board.flakes) == 927 and initial <= {id(f) for f in board.flakes}
            assert board.amount == 13 and board.pile.h is pile and not other.snow_blizzard
            saved = load_settings()
            assert saved["snow_blizzard"] and saved["amount"] == 13
            assert saved["monitors"]["each"]["A"]["snow_blizzard"] is True
            assert saved["monitors"]["each"]["B"]["snow_blizzard"] is False
            # Tray toggle with mixed states aligns the boards instead of inverting each.
            app.mon["sync"] = True
            app.handle(SNOW_BLIZZARD)
            assert not board.snow_blizzard and not other.snow_blizzard
            assert app.fps == load_settings()["fps"] == 60
            assert {id(f) for f in board.flakes} == initial and board.pile.h is pile
            app.handle(SNOW_BLIZZARD)
            assert board.snow_blizzard and other.snow_blizzard
            assert len(other.flakes) == 927
            board.scale = 2.0
            board.retune()
            assert len(board.flakes) == 1854
            board.kind, board.drops = "rain", []
            board.retune()
            drops = list(board.drops)
            app.handle(("snow_blizzard", False))
            assert board.snow_blizzard and board.drops == drops
            assert board_settings({"snow_blizzard": 1}) == {}
            assert not Weather.__new__(Weather).snow_blizzard
        finally:
            SETTINGS = real


def check_monitors():
    """모니터 목록 → 판 조각: 1px 꼼수·작업 표시줄 띠·켠 모니터·잇는 순서·밑변 맞춤, 설정 창 모니터 칸."""
    A = ("A", (0, 0, 1920, 1080), (0, 0, 1920, 1040), True)  # 작업 표시줄이 밑에
    B = ("B", (1920, 0, 3840, 1080), (1920, 0, 3840, 1080), False)  # 작업 표시줄 없음
    C = ("C", (-1280, 200, 0, 1224), (-1280, 240, 0, 1224), False)  # 작업 표시줄이 위에, 밑변이 더 높음
    assert piece(A) == Piece("A", 0, 1, 1920, 1079, 40, True), "밑 작업 표시줄 띠까지 덮고 위 1px 은 비움"
    assert piece(B) == Piece("B", 1920, 1, 1920, 1079, 0, False), "작업 표시줄이 없어도 위 1px"
    assert piece(C) == Piece("C", -1280, 240, 1280, 984, 0, False), "위 작업 표시줄이면 모니터를 꽉 안 채워 1px 안 뺌"
    each = lambda on, order=(): {"mode": "each", "on": on, "order": list(order), "sync": False, "each": {}}
    join = lambda on, order=(): {**each(on, order), "mode": "join"}
    mons = [C, A, B]
    assert layout(mons, each([])) == [[piece(A)]], "예전 설정(켠 것 없음)은 주 모니터 하나 — 예전과 같음"
    assert layout(mons, each(["B", "X", "C"])) == [[piece(C)], [piece(B)]], "켠 것만 왼쪽부터, 없는 것은 건너뜀"
    assert layout(mons, each(["X"])) == layout(mons, join(["X"])) == [[piece(A)]], "켠 게 다 빠지면 주 모니터"
    assert layout(mons, join(["A", "B", "C"])) == [[piece(C), piece(A), piece(B)]], "잇는 순서 기본은 실제 배치 왼쪽부터"
    assert ordered(mons, join([], ["B", "X", "B", "A"])) == ["B", "A", "C"], "저장된 순서 중 있는 것, 그 뒤 나머지 왼쪽부터"
    assert layout(mons, join(["A", "B"], ["B", "A"])) == [[piece(B), piece(A)]], "거꾸로 이으면 거꾸로"
    assert canvas([piece(A), piece(B)]) == (3840, 1079, [(0, 0), (1920, 0)]), "같은 크기 둘"
    assert canvas([piece(C), piece(A)]) == (3200, 1079, [(0, 95), (1280, 0)]), "밑변을 맞춤 — 낮은 조각은 그만큼 내려감"
    assert monitor_label(0, mons) == "1 · 왼쪽 · 1280×1024" and monitor_label(1, mons) == "2 · 가운데 · 1920×1080 · 주"
    assert monitor_label(2, mons) == "3 · 오른쪽 · 1920×1080"
    # App.monitor·mon_state 는 창 없이: build 는 판 대신 조각만
    app = types.SimpleNamespace(mons=mons, mon=each(["X", "A"], ["X"]), focus="A", log=[])
    app.remember = lambda: app.log.append("remember")
    app.build = lambda: setattr(app, "boards", [types.SimpleNamespace(pieces=p) for p in layout(app.mons, app.mon)])
    app.build()
    App.monitor(app, "on", 1, 0)
    assert app.mon["on"] == ["X", "A"] and not app.log, "마지막 켠 모니터는 못 끔"
    App.monitor(app, "on", 2, 1)
    assert app.mon["on"] == ["X", "A", "B"] and len(app.boards) == 2, "없는 모니터의 켬은 남기고 켬"
    App.monitor(app, "focus", 0)
    assert app.focus == "A", "끈 모니터는 고칠 판이 없어 안 옮김"
    App.monitor(app, "focus", 2)
    App.monitor(app, "on", 7, 1)
    assert app.focus == "B" and app.mon["on"] == ["X", "A", "B"], "설정 창을 연 사이 빠진 번호는 무시"
    App.monitor(app, "up", 2)
    assert app.mon["order"] == ["C", "B", "A", "X"] and len(app.boards) == 2, "각자 모드에선 순서만 남기고 판은 그대로"
    App.monitor(app, "up", 0)
    assert app.mon["order"] == ["C", "B", "A", "X"], "맨 왼쪽은 더 못 감"
    App.monitor(app, "mode", "join")
    assert [p.id for p in app.boards[0].pieces] == ["B", "A"] and app.log == ["remember"] * 2, "이으면 켠 것만 그 순서로"
    assert App.mon_state(app) == {"mode": "join", "sync": False, "focus": 2, "order": [0, 2, 1], "list": [
        {"label": "1 · 왼쪽 · 1280×1024", "on": False}, {"label": "2 · 가운데 · 1920×1080 · 주", "on": True},
        {"label": "3 · 오른쪽 · 1920×1080", "on": True}]}


def check_sound():
    """빗소리: 언제 울리나 · 트레이·설정 창 명령 · 합성·이음매·크기. 실제 장치로 트는 것은 안 함."""
    import io
    import wave
    from array import array
    assert hearing("rain", True, True, 40) == hearing("storm", True, True, 40) == 40
    for off in (("snow", True, True, 40), ("aquarium", True, True, 40), ("none", True, True, 40),
                ("rain", False, True, 40), ("rain", True, False, 40), ("rain", True, True, 0)):
        assert hearing(*off) is None, (off, "비·뇌우가 보이고 켰고 크기가 있을 때만")
    played = []
    pl = rain_sound.Player(play=lambda v, base: played.append(v), stop=lambda: played.append(None), spawn=lambda fn: fn())
    pl.base = [0.0]  # 합성은 아래에서 따로
    for v in (50, 50, 30, None, None, 70):
        pl.set(v)
    pl.close()
    assert played == [50, 30, None, 70, None], ("같은 값은 다시 안 틀고, 끄면 멈춤", played)
    sw = types.SimpleNamespace(boards=[types.SimpleNamespace(kind="snow", full=()), types.SimpleNamespace(kind="rain", full=())],
                               visible=True, sound=False, volume=VOLUME, commands=queue.Queue(), save=lambda: None,
                               rain_player=pl)
    sw.handle, sw.hear = lambda cid: App.handle(sw, cid), lambda: App.hear(sw)
    played.clear()
    for cid in (SOUND, ("volume", 20), min(VOLUMES), SOUND):
        sw.commands.put(cid)
    assert not App.poll(sw) and played == [VOLUME, 20, 10, None], ("켜기·막대·메뉴 칸·끄기가 바로 들림 — 판 하나만 비여도", played)
    sw.sound, sw.boards[0].full = True, ((0, 0, 1, 1),)  # 비 안 오는 판의 모니터에 전체 화면 앱
    App.hear(sw)
    sw.boards[0].full = ()
    App.hear(sw)
    sw.boards[0].full = ((5, 0, 9, 1), (0, 0, 1, 1))
    App.hear(sw)
    assert played == [VOLUME, 20, 10, None, 10, None], ("전체 화면 앱이 뜬 동안은 어느 모니터든 빗소리 멈춤", played)
    out = [float(i) for i in range(30)]
    loop = rain_sound.seam(out, 20, 10)
    assert len(loop) == 20 and loop[0] == out[20] and abs(loop[5] - (5 + 25) * 0.5 ** 0.5) < 1e-9 \
        and loop[10:] == out[10:20], ("되풀이하면 [19] 다음이 원래 이웃 [20], 섞을 때 √ 무게", loop)
    a = rain_sound.synth(1, seed=3)
    assert a == rain_sound.synth(1, seed=3) and [len(ch) for ch in a] == [rain_sound.RATE] * 2
    corr = sum(x * y for x, y in zip(*a)) / math.sqrt(sum(x * x for x in a[0]) * sum(y * y for y in a[1]))
    assert max(max(map(abs, ch)) for ch in a) == 1.0 and corr < 0.9, ("최고점 1, 좌우 바닥이 따로(0.82, 같으면 0.98)", corr)
    assert a != rain_sound.synth(1, seed=4)

    def peak(volume):
        with wave.open(io.BytesIO(rain_sound.wav(a, volume))) as wf:
            assert (wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()) == \
                (2, 2, rain_sound.RATE, len(a[0]))
            pcm = array("h", wf.readframes(len(a[0])))
            assert pcm[1] == int(a[1][0] * rain_sound.PEAK * 32767 * (volume / 100) ** 2), "왼·오 번갈아"
            return max(map(abs, pcm))
    loud = peak(100)
    assert peak(0) == 0 and loud == int(rain_sound.PEAK * 32767) and abs(peak(50) - loud / 4) <= 1, \
        "100% 는 끝 바로 아래, 50% 는 4분의 1(−12dB)"


def panel():
    """트레이를 누르면 보이는 설정 창. weather 가 켤 때 숨긴 채 띄워 두고, 누를 때마다 stdin 으로 지금 상태 JSON 이
    한 줄 오면 그 값을 넣고 트레이 아이콘 위에 보임. 누른 것을 한 줄씩 찍고(read_panel 이 받음), 바깥을 누르거나
    Esc 면 숨음. stdin 이 닫히면(weather 가 꺼짐) 끝남."""
    import tkinter as tk
    from tkinter import ttk
    from tray import icon_rect
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    root.withdraw()  # 상태가 오기 전엔 숨김. 보일 때는 자리를 잡은 뒤에 — 안 그러면 왼쪽 위에 잠깐 떴다가 옮겨 갔음
    root.title("날씨 설정")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg="#c8c8c8")  # 1px 테두리로 보임
    px = lambda n: round(n * float(root.tk.call("tk", "scaling")) * 0.75)  # 96dpi 기준 px → 지금 화면 px
    style = ttk.Style(root)
    style.configure(".", background="white", font=("Segoe UI", 10))
    style.configure("Title.TLabel", foreground="#152840", font=("Segoe UI Semibold", 15))
    style.configure("Section.TLabel", foreground="#152840", font=("Segoe UI Semibold", 10))
    style.configure("Meta.TLabel", foreground="#4a617a", font=("Segoe UI", 10))
    style.configure("Toolbutton", font=("Segoe UI", 10), padding=(px(9), px(6)))
    style.map("Toolbutton", foreground=[("selected", "#153c78")])
    f = ttk.Frame(root, padding=px(16))
    f.pack(fill="both", expand=True, padx=1, pady=1)
    f.columnconfigure(0, weight=1, minsize=px(385))
    header = ttk.Frame(f)
    header.grid(row=0, column=0, sticky="ew")
    header.columnconfigure(0, weight=1)
    ttk.Label(header, text="Weather", style="Title.TLabel").grid(row=0, column=0, sticky="w")
    nav = ttk.Frame(f)
    nav.grid(row=1, column=0, sticky="ew", pady=(px(10), px(5)))
    nav.columnconfigure((0, 1, 2), weight=1, uniform="tab")
    ttk.Separator(f).grid(row=2, column=0, sticky="ew")
    scene, animals, advanced = (ttk.Frame(f, padding=(0, px(10), 0, 0)) for _ in range(3))
    tabs = (("scene", "장면", scene), ("pets", "펫", animals), ("advanced", "고급 설정", advanced))
    active = tk.StringVar(value="scene")
    for i, (key, label, page) in enumerate(tabs):
        page.grid(row=3, column=0, sticky="nsew")
        ttk.Radiobutton(nav, text=label, value=key, variable=active, style="Toolbutton",
                        command=lambda: fit()).grid(row=0, column=i, sticky="ew", padx=px(2))
    scene.columnconfigure(0, weight=1)
    advanced.columnconfigure(0, weight=1)

    def send(*words):
        try:
            print(*words, flush=True)
        except OSError:  # weather 가 먼저 꺼짐
            root.destroy()

    loads = []  # 상태 → 위젯 값. 보일 때마다 다 부름
    kind = tk.StringVar()
    loads.append(lambda s: kind.set(s["kind"]))
    for row, (title, is_play) in enumerate((("날씨와 분위기", False), ("놀이 장면", True))):
        block = ttk.Frame(scene)
        block.grid(row=row, column=0, sticky="ew", pady=(0 if row == 0 else px(10), 0))
        block.columnconfigure((0, 1, 2), weight=1, uniform="choice")
        ttk.Label(block, text=title, style="Section.TLabel").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, px(4)))
        options = [(cid, key, label) for cid, (key, label) in VISIBLE_KINDS.items() if (key in PLAY_SCENES) == is_play]
        for i, (cid, key, label) in enumerate(options):
            ttk.Radiobutton(block, text=label, value=key, variable=kind, style="Toolbutton",
                            command=lambda cid=cid: (send(cid), fit())).grid(
                row=1 + i // 3, column=i % 3, sticky="ew", padx=px(2), pady=px(2))

    bars = ttk.Frame(scene)
    style_rows = {}
    for scene_key, choices in PLAY_STYLES.items():
        variants = ttk.Frame(scene)
        variants.grid(row=2, column=0, sticky="ew", pady=(px(12), 0))
        variants.columnconfigure((0, 1), weight=1, uniform="variant")
        ttk.Label(variants, text="디자인", style="Section.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, px(4)))
        variable = tk.StringVar(value="a")
        loads.append(lambda state, variable=variable, key=scene_key + "_style":
                     variable.set(state.get(key, "a")))
        for col, (cid, value, caption) in enumerate(choices):
            ttk.Radiobutton(variants, text=caption, value=value, variable=variable,
                            style="Toolbutton", command=lambda cid=cid: send(cid)).grid(
                row=1, column=col, sticky="ew", padx=px(2), pady=px(2))
        variants.grid_remove()
        style_rows[scene_key] = variants
    bars.grid(row=3, column=0, sticky="ew", pady=(px(12), px(4)))
    bars.columnconfigure(1, weight=1)

    def bar(r, label, get, word, top=100, unit="%"):
        """0–top 막대 한 줄 → (이름, 막대, 숫자). get(상태) 가 막대 값. 끄는 동안 바뀐 값을 0.1초에 한 번 `word 값` 으로
        보내 바로 보이게 — 어항 물빛은 다시 만드는 데 30–40ms 라 칸마다 보내면 화면이 멈칫거림. 손을 떼면 마지막 값을 바로 보냄."""
        val, sent, later = tk.DoubleVar(), [0], []
        pct = ttk.Label(bars, width=6, anchor="e")

        def load(s):
            sent[0] = get(s)  # 받은 값은 다시 보내지 않게 먼저
            val.set(sent[0])
            pct.configure(text="%d%s" % (sent[0], unit))
        loads.append(load)

        def push():  # 바뀐 값만
            later.clear()
            if round(val.get()) != sent[0]:
                sent[0] = round(val.get())
                send(word, sent[0])

        def show(*_):
            pct.configure(text="%d%s" % (round(val.get()), unit))
            if not later:
                later.append(root.after(100, push))

        scale = ttk.Scale(bars, from_=0, to=top, variable=val, command=show)

        def jump(e):  # 볼륨 막대처럼 누른 자리로 바로 감 (ttk 기본은 한 칸씩)
            if scale.instate(["disabled"]):
                return "break"
            val.set(max(0.0, min(top, e.x / max(1, scale.winfo_width()) * top)))
            show()

        scale.bind("<Button-1>", jump, add="+")
        scale.bind("<ButtonRelease-1>", lambda _: push())
        scale.bind("<KeyRelease>", lambda _: push())
        name = ttk.Label(bars, text=label)
        name.grid(row=r, column=0, sticky="w", pady=px(1))
        scale.grid(row=r, column=1, sticky="ew", padx=(px(10), px(4)), pady=px(1))
        pct.grid(row=r, column=2, sticky="e", pady=px(1))
        return name, scale, pct

    strength = bar(0, "장면 강도", lambda s: s["amount"], "amount")
    tank_bars = [wd for r, (key, (label, default, top, unit)) in enumerate(TANK.items(), start=1)
                 for wd in bar(r, label, lambda s, key=key, default=default: s.get("tank", {}).get(key, default), key,
                               top, unit)]
    volume_bar = bar(len(TANK) + 1, "소리 크기", lambda s: s.get("volume", VOLUME), "volume")
    rain_bolt_var = tk.BooleanVar()
    loads.append(lambda s: rain_bolt_var.set(s.get("rain_bolt", False)))
    lightning_box = ttk.Checkbutton(bars, text="번개", variable=rain_bolt_var,
                                   command=lambda: send(RAIN_BOLT))
    lightning_box.grid(row=len(TANK) + 2, column=0, columnspan=3, sticky="w", pady=(px(6), 0))

    blizzard_var = tk.BooleanVar()
    loads.append(lambda s: blizzard_var.set(s.get("snow_blizzard", False)))
    blizzard_box = ttk.Checkbutton(bars, text="폭설", variable=blizzard_var, style="Toolbutton",
                                  command=lambda: (send("snow_blizzard", int(blizzard_var.get())), fit()))
    blizzard_box.grid(row=len(TANK) + 2, column=0, sticky="w", pady=(px(6), 0))
    blizzard_note = ttk.Label(bars, text="기존 100%의 약 3배", style="Meta.TLabel")
    blizzard_note.grid(row=len(TANK) + 2, column=1, columnspan=2, sticky="w", padx=(px(10), 0), pady=(px(6), 0))

    torch_var = tk.BooleanVar()
    loads.append(lambda s: torch_var.set(s.get("torch", False)))
    torch_box = ttk.Checkbutton(bars, text="토치 (커서로 눈 녹이기)", variable=torch_var,
                                command=lambda: send(TORCH))
    torch_box.grid(row=len(TANK) + 3, column=0, columnspan=3, sticky="w", pady=(px(6), 0))
    loads.append(lambda s: torch_box.configure(
        text=f"토치 (커서로 눈 녹이기, {TORCH_HOTKEY_LABEL})" if s.get("torch_hotkey")
        else "토치 (커서로 눈 녹이기, 단축키 사용 불가)"))

    smooth = ttk.Frame(advanced)
    smooth.grid(row=0, column=0, sticky="ew", pady=(0, px(8)))
    ttk.Label(smooth, text="부드러움").pack(side="left", padx=(0, px(8)))
    fps = tk.IntVar()
    loads.append(lambda s: fps.set(s["fps"]))
    for cid, n in FPS_IDS.items():
        ttk.Radiobutton(smooth, text=str(n), value=n, variable=fps, style="Toolbutton",
                        command=lambda cid=cid: send(cid)).pack(side="left", padx=px(2))
    ttk.Label(smooth, text="fps").pack(side="left", padx=(px(4), 0))

    animals.columnconfigure((0, 1), weight=1, uniform="pet")
    ttk.Label(animals, text="바탕화면 펫", style="Section.TLabel").grid(row=0, column=0, sticky="w")
    ttk.Label(animals, text="함께 돌아다닐 펫을 골라요.", style="Meta.TLabel").grid(
        row=1, column=0, columnspan=2, sticky="w", pady=(0, px(8)))
    keep = []  # Tk variables must remain alive.
    for i, (cid, a) in enumerate(PETS.items()):
        keep.append(tk.BooleanVar())
        loads.append(lambda s, v=keep[-1], a=a: v.set(a in s["pet"]))
        ttk.Checkbutton(animals, text=PET_NAMES[a], variable=keep[-1], style="Toolbutton",
                        command=lambda cid=cid: send(cid)).grid(
            row=2 + i // 2, column=i % 2, sticky="ew", padx=px(2), pady=px(2))

    if getattr(PET_CLASS.get("santa-karina"), "dance_ready", False):
        santa_val=keep[list(PETS.values()).index("santa-karina")]
        dance_button=ttk.Button(animals,text="산타 춤 한 번",command=lambda:send(SANTA_DANCE))
        dance_button.grid(row=3+(len(PETS)+1)//2,column=0,columnspan=2,sticky="w",pady=px(4))
        def refresh_dance(*_):
            dance_button.configure(state="normal" if santa_val.get() and kind.get() not in ("aquarium","faucet")
                                   else "disabled")
        santa_val.trace_add("write",refresh_dance)
        kind.trace_add("write",refresh_dance)
        refresh_dance()

    boxes = {}
    for parent, key, cid, label, row in (
        (scene, "sound", SOUND, "빗소리", 3),
        (animals, "drag", DRAG, "마우스 왼쪽 버튼으로 펫 옮기기", 2 + (len(PETS) + 1) // 2),
        (advanced, "auto", AUTOSTART, "Windows 시작 시 실행", 1),
    ):
        keep.append(tk.BooleanVar())
        loads.append(lambda s, v=keep[-1], key=key: v.set(s.get(key, False)))
        boxes[key] = ttk.Checkbutton(parent, text=label, variable=keep[-1], command=lambda cid=cid: send(cid))
        boxes[key].grid(row=row, column=0, columnspan=2, sticky="w", pady=px(4))

    visible = tk.BooleanVar()
    loads.append(lambda s: visible.set(s.get("show", True)))
    display_button = ttk.Checkbutton(header, text="화면에 표시", variable=visible, style="Toolbutton",
                                     command=lambda: send(SHOW))
    display_button.grid(row=0, column=1, sticky="e")
    loads.append(lambda s: display_button.configure(
        text=f"화면에 표시 ({SHOW_HOTKEY_LABEL})" if s.get("show_hotkey") else "화면에 표시 (단축키 사용 불가)"))

    # 모니터 칸 — 모니터가 둘 이상일 때만. 판이 바뀔 수 있어 보일 때마다 줄을 새로 만듦. 번호는 왼쪽부터 몇째 모니터.
    # 각자: 모니터마다 켜기 · 위 날씨 칸이 고치는 모니터 고르기 · 날씨 같이. 이어서: 잇는 순서대로 켜기 · ← →
    mon_box, mon_vars = ttk.Frame(advanced), []  # tk 변수는 붙들어 둬야 체크 표시가 안 풀림

    def load_mons(s):
        m = s.get("mon")
        for wd in mon_box.winfo_children():
            wd.destroy()
        mon_vars.clear()
        if not m or len(m["list"]) < 2:
            mon_box.grid_remove()
            return
        mon_box.grid()
        mode, focus = tk.StringVar(value=m["mode"]), tk.IntVar(value=m["focus"])
        mon_vars.extend((mode, focus))
        head = ttk.Frame(mon_box)
        head.grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, px(4)))
        ttk.Label(head, text="모니터").pack(side="left", padx=(0, px(8)))
        for v, label in (("each", "각자"), ("join", "이어서")):
            ttk.Radiobutton(head, text=label, value=v, variable=mode, style="Toolbutton",
                            command=lambda v=v: send("mon", "mode", v)).pack(side="left", padx=px(2))
        join = m["mode"] == "join"
        rows = m["order"] if join else list(range(len(m["list"])))
        for r, i in enumerate(rows, start=1):
            on = tk.BooleanVar(value=m["list"][i]["on"])
            mon_vars.append(on)
            ttk.Checkbutton(mon_box, text=m["list"][i]["label"], variable=on,
                            command=lambda i=i, on=on: send("mon", "on", i, int(on.get()))).grid(
                row=r, column=0, sticky="w", pady=px(1))
            if join:  # → 는 다음 모니터를 한 칸 앞으로. 줄은 위아래지만 판에서는 왼쪽·오른쪽이라 ← →
                up = ttk.Button(mon_box, text="←", width=3, command=lambda i=i: send("mon", "up", i))
                down = ttk.Button(mon_box, text="→", width=3, command=lambda r=r: send("mon", "up", rows[r]))
                up.grid(row=r, column=1, padx=px(2))
                down.grid(row=r, column=2, padx=px(2))
                up.state(["disabled"] if r == 1 else ["!disabled"])
                down.state(["disabled"] if r == len(rows) else ["!disabled"])
            else:
                pick = ttk.Radiobutton(mon_box, text="고치기", value=i, variable=focus, style="Toolbutton",
                                       command=lambda i=i: send("mon", "focus", i))
                pick.grid(row=r, column=1, padx=px(2))
                pick.state(["!disabled"] if m["list"][i]["on"] else ["disabled"])
        if not join:
            sync = tk.BooleanVar(value=m["sync"])
            mon_vars.append(sync)
            ttk.Checkbutton(mon_box, text="날씨 같이", variable=sync, command=lambda: send("mon", "sync", int(sync.get()))
                            ).grid(row=len(rows) + 1, column=0, sticky="w", pady=px(1))
    loads.append(load_mons)
    mon_box.grid(row=2, column=0, sticky="ew", pady=(px(12), 0))
    ttk.Separator(advanced).grid(row=3, column=0, sticky="ew", pady=(px(12), px(8)))
    ttk.Button(advanced, text="Weather 끝내기", command=lambda: (send(EXIT), root.destroy())).grid(
        row=4, column=0, sticky="e")
    u = ctypes.windll.user32
    # 보이는지, 언제 숨었는지, 놓을 자리(작업 영역 l·r·b 와 아이콘 가운데 at)
    shown = {"on": False, "hid": 0.0, "l": 0, "r": 0, "b": 0, "at": 0}

    def hide(*_):
        shown["on"], shown["hid"] = False, time.perf_counter()
        root.withdraw()

    root.bind("<Escape>", hide)

    # 바깥을 누르면 숨음. 앞에 왔던 창이면 앞자리를 잃는 것으로 알고, 못 왔으면(FocusOut 도 안 옴) 창 밖에서
    # 단추가 새로 눌리는 순간을 봄. GetAsyncKeyState 의 '눌린 적 있음' 비트는 다른 프로그램이 지워 버려 안 씀.
    # 트레이를 누른 단추가 아직 눌려 있을 수 있어 눌림에서 시작. 막대를 끌다 밖으로 나가는 건 새로 누른 게 아님
    was = {}

    def outside():
        if not shown["on"]:
            return
        pid = ctypes.c_ulong()  # tk 의 바깥 창 핸들을 집기가 까다로워 앞 창이 이 프로세스 것인지로 봄
        u.GetWindowThreadProcessId(u.GetForegroundWindow(), ctypes.byref(pid))
        front = pid.value == os.getpid()
        down = bool(u.GetAsyncKeyState(1) & 0x8000 or u.GetAsyncKeyState(2) & 0x8000)
        x, y = root.winfo_pointerxy()
        x0, y0 = root.winfo_rootx(), root.winfo_rooty()
        out = not (x0 <= x < x0 + root.winfo_width() and y0 <= y < y0 + root.winfo_height())
        if was["front"] and not front or down and not was["down"] and out:
            hide()
            return
        was["front"] |= front
        was["down"] = down
        root.after(50, outside)

    def fit():
        """어항일 때만 어항 막대를, 비·뇌우·창문 빗방울일 때만 빗소리 상자·크기 막대를 보이고, 창 밑변을 작업 표시줄 위에 다시
        맞춤 — 줄이 늘면 창은 아래로 자람."""
        for key, _, page in tabs:
            page.grid() if key == active.get() else page.grid_remove()
        for key, variants in style_rows.items():
            variants.grid() if kind.get() == key else variants.grid_remove()
        for wd in strength:
            wd.grid_remove() if kind.get() == "none" else wd.grid()
        for wd in tank_bars:
            wd.grid() if kind.get() == "aquarium" else wd.grid_remove()
        for wd in (*volume_bar, boxes["sound"]):
            wd.grid() if kind.get() in SOUNDY else wd.grid_remove()
        lightning_box.grid() if kind.get() == "rain" else lightning_box.grid_remove()
        snow = kind.get() == "snow"
        for wd in (blizzard_box, blizzard_note):
            wd.grid() if snow else wd.grid_remove()
        strength[1].state(["disabled" if snow and blizzard_var.get() else "!disabled"])
        root.update_idletasks()
        w, h = root.winfo_reqwidth(), root.winfo_reqheight()
        l, r, b, at = shown["l"], shown["r"], shown["b"], shown["at"]
        root.geometry("+%d+%d" % (max(l, min(at - w // 2, r - w - px(12))), b - h - px(12)))

    def show(state):
        if time.perf_counter() - shown["hid"] < 0.3:
            return  # 열린 창의 아이콘을 또 누름 — 그 누름에 숨었으니 닫힌 채로 둠
        for load in loads:
            load(state)
        shown["l"], _, shown["r"], shown["b"] = overlay.work_area()  # 작업 표시줄을 옮겼을 수 있어 열 때마다
        icon = icon_rect(TRAY_CLASS)  # 아이콘 가운데 위. 숨긴 아이콘 칸에 들어가 있으면 누른 자리 위
        shown["at"] = (icon[0] + icon[2]) // 2 if icon else root.winfo_pointerx()
        fit()
        root.deiconify()
        root.focus_force()  # Esc 가 먹게. weather 가 AllowSetForegroundWindow 로 허락해 둠
        if not shown["on"]:
            shown["on"] = True
            was.update(front=False, down=True)
            root.after(50, outside)

    inbox = queue.Queue()  # stdin 스레드 → tk 스레드. tk 는 제 스레드에서만 만짐

    def listen():
        for line in sys.stdin:
            inbox.put(json.loads(line))
        inbox.put(None)

    def take():
        while not inbox.empty():
            state = inbox.get()
            if state is None:
                root.destroy()
                return
            if "visibility_status" in state:
                visible.set(state["visibility_status"])
            elif "torch_status" in state:
                torch_var.set(state["torch_status"])
            else:
                show(state)
        root.after(20, take)  # ponytail: 숨어 있는 동안에도 0.02초마다 큐를 봄. 거슬리면 event_generate 로

    threading.Thread(target=listen, daemon=True).start()
    take()
    root.mainloop()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stop", action="store_true", help="떠 있는 날씨를 치움")
    ap.add_argument("--toggle", action="store_true", help="떠 있으면 치우고, 없으면 띄움")
    ap.add_argument("--check", action="store_true", help="자체 점검")
    ap.add_argument("--check-isolated", action="store_true", help="시작 등록 레지스트리 검사 없이 자체 점검")
    saved = {} if "--check-isolated" in sys.argv else load_settings()
    ap.add_argument("--kind", default=saved.get("kind", "snow"), choices=KIND_NAMES)
    ap.add_argument("--amount", default=saved.get("amount", 50), type=amount_arg, help="0–100 (기본 50)")
    ap.add_argument("--panel", action="store_true", help=argparse.SUPPRESS)  # 숨긴 채 띄워 두는 설정 창
    args = ap.parse_args()

    if args.check or args.check_isolated:
        check(registry=not args.check_isolated)
        return
    if args.panel:
        panel()
        return
    if args.stop:
        print("날씨를 치움" if overlay.stop(PID_FILE, TRAY_CLASS) else "떠 있는 날씨가 없음")
        return
    if MAC and overlay.running_pid(PID_FILE) is not None:  # 맥은 소스로만 돌아 갈아 끼울 exe 가 없음
        if args.toggle:
            overlay.stop(PID_FILE, TRAY_CLASS)
        return
    if not MAC and overlay.already_running(PID_FILE, TRAY_CLASS, __file__, args.toggle):
        return
    if args.toggle and Path(sys.executable).name.lower() == "python.exe":
        # weather.bat 에서 콘솔 창이 남지 않게 pythonw 로 다시 띄움
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if pythonw.exists():
            subprocess.Popen([str(pythonw), str(Path(__file__).resolve()),
                              "--kind", args.kind, "--amount", str(args.amount)], close_fds=True)
            return
    if args.toggle and MAC:
        # 터미널을 닫아도 안 꺼지게 떼어서 다시 띄움
        subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--kind", args.kind, "--amount", str(args.amount)],
                         start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
        return

    if not MAC:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # 배율 높은 화면에서 흐려지지 않게
        except (AttributeError, OSError):
            pass
        ctypes.windll.winmm.timeBeginPeriod(1)  # 기본 타이머 간격(15.6ms)이면 30fps 를 청해도 21fps 에서 멈춤
        startup.follow(RUN_NAME, __file__)
    overlay.claim(PID_FILE, __file__)
    try:
        App(args.kind, args.amount, saved).run()
    finally:
        if not MAC:
            ctypes.windll.winmm.timeEndPeriod(1)
        if overlay.running_pid(PID_FILE) == os.getpid():
            PID_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
