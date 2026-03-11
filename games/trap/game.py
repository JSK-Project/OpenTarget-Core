# games/trap/game.py


import pygame
import random
import math
import time
import cv2
from collections import deque
from core.base_game import BaseGame

# =========================
# Trap（トラップ）設定
# =========================
TOTAL_TARGETS = 25

LAUNCH_BASE_DELAY = 2.0
LAUNCH_JITTER = 0.5

GRAVITY = 900.0

ANGLE_MIN_DEG = -22.0
ANGLE_MAX_DEG = 22.0
SPEED_MIN = 900.0
SPEED_MAX = 1200.0

CLAY_RADIUS_RATIO = 0.018
HIT_RADIUS_MULT = 1.5

BOX_BORDER = (0, 255, 120)
BOX_FILL = (0, 0, 0)

STATE_SELECT_MODE = "SELECT_MODE"
STATE_COUNTDOWN = "COUNTDOWN"
STATE_WAIT_CALL = "WAIT_CALL"
STATE_WAIT_LAUNCH = "WAIT_LAUNCH"
STATE_IN_FLIGHT = "IN_FLIGHT"
STATE_SHATTER = "SHATTER"
STATE_RESULT = "RESULT"

CLAY_DRAW_SCALE_START = 1.5
CLAY_DRAW_SCALE_END = 0.85

PLAYER_INTRO_SEC = 2.0

HILITE_BORDER = (220, 220, 220)
HILITE_WIDTH = 4
HILITE_FILL = (25, 25, 25)
HILITE_FILL_ON = True

SELECT_INPUT_LOCK_SEC = 1.2  # 起動直後/画面遷移直後の誤ショット対策


class Clay:
    def __init__(self, x, y, vx, vy, r):
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.r = r
        self.spawn_t = time.monotonic()

    def update(self, dt):
        self.vy += GRAVITY * dt
        self.x += self.vx * dt
        self.y += self.vy * dt

    def is_offscreen(self, w, h):
        return (self.x < -self.r or self.x > w + self.r or
                self.y < -self.r or self.y > h + self.r)

        
    def draw_radius(self, now):
        t = max(0.0, min(1.0, (now - self.spawn_t) / 1.2))
        scale = (CLAY_DRAW_SCALE_START * (1.0 - t)) + (CLAY_DRAW_SCALE_END * t)
        return max(1, int(self.r * scale))


class TrapGame(BaseGame):
    REQUIRES_CALIBRATION = True
    REQUIRES_LASER_ENGINE = True
    WINDOW_TITLE = "Trap Shooting (25 targets)"

    def __init__(self, sett, sound):
        super().__init__(sett, sound)

        self.load_sounds([
            ("shot", "shot.wav", 0.7),
            ("set", "set.wav", 0.7),
            ("hit", "hit.wav", 0.7),
            ("launch", "clay_launch.wav", 0.9),
        ])

        self.bg_image = self.load_image("background.png")
        self.bg_image = pygame.transform.scale(
            self.bg_image, (self.s.display_w, self.s.display_h)
        )

        self.play_mode = 1
        self.state = STATE_SELECT_MODE
        self.countdown_start = None
        self.select_lock_until = time.monotonic() + SELECT_INPUT_LOCK_SEC

        # 二重消費防止（shot.idがある前提。無ければ常に通す）
        self._last_consumed_shot_id = -1

        self.current_player = 0  # 0=P1, 1=P2
        self.shots_used = [0, 0]
        self.hits = [0, 0]
        self.boxes = [[None] * TOTAL_TARGETS, [None] * TOTAL_TARGETS]
        self.current_fixed_box = [-1, -1]

        self.clay = None
        self.launch_time = None
        self.shatter_until = None
        self.shatter_particles = []

        self.last_shots = []

        base = min(self.s.display_w, self.s.display_h)
        self.clay_r = int(base * CLAY_RADIUS_RATIO)

        # --- クレー位置履歴（shot.t で巻き戻して判定する） ---
        self._clay_hist = deque(maxlen=120)  # 60fps想定で2秒ぶん

    def run(self, picam2, engine):
        while True:
            if not self.handle_common_events():
                break

            frame = cv2.flip(picam2.capture_array(), -1)
            now = time.monotonic()

            shot = engine.get_shot_data(frame, now=now)  # 1回だけ
            shot_id = getattr(shot, "id", None) if shot is not None else None
            shot_ok = (shot is not None) and (shot_id is None or shot_id != self._last_consumed_shot_id)
            if shot_ok and shot_id is not None:
                self._last_consumed_shot_id = shot_id

            if shot_ok:
                sx = int(shot.nx * self.s.display_w)
                sy = int(shot.ny * self.s.display_h)
                self.last_shots.append((sx, sy, now))
                if len(self.last_shots) > 80:
                    self.last_shots = self.last_shots[-80:]

            if self.state == STATE_SELECT_MODE:
                self.clock.tick(60)
                if shot_ok and now >= self.select_lock_until:
                    self.play_sound("confirm")
                    self.select_mode_by_shot(shot)

            elif self.state == STATE_COUNTDOWN:
                self.clock.tick(60)
                dur = PLAYER_INTRO_SEC if self.play_mode == 2 else 3.0
                if now - self.countdown_start >= dur:
                    self.state = STATE_WAIT_CALL

            elif self.state == STATE_WAIT_CALL:
                self.clock.tick(60)
                if shot_ok:
                    self.play_sound("set")
                    self.schedule_launch(now)

            elif self.state == STATE_WAIT_LAUNCH:
                self.clock.tick(60)
                if now >= self.launch_time:
                    self.spawn_clay(now)
                    p = self.current_player
                    self.current_fixed_box[p] = self.shots_used[p]
                    self.state = STATE_IN_FLIGHT

            elif self.state == STATE_IN_FLIGHT:
                dt = self.clock.tick(60) / 1000.0
                if self.clay is not None:
                    self.clay.update(dt)

                # 履歴は「更新後の座標」に「更新後の時刻」を付ける
                now2 = time.monotonic()
                if self.clay is not None:
                    self._clay_hist.append((now2, float(self.clay.x), float(self.clay.y)))

                if shot_ok:
                    self.resolve_shot(shot, now2)  # miss/hitの音はここ

                if self.clay and self.clay.is_offscreen(self.s.display_w, self.s.display_h):
                    self.resolve_miss_timeout()

            elif self.state == STATE_SHATTER:
                self.clock.tick(60)
                if now >= self.shatter_until:
                    self.next_target_or_turn(now)

            elif self.state == STATE_RESULT:
                self.clock.tick(60)
                if shot_ok:
                    self.reset_all()

            self.draw()

    def clay_pos_at(self, t: float):
        if not self._clay_hist:
            return None
        tt, x, y = min(self._clay_hist, key=lambda e: abs(e[0] - t))
        return x, y

    def select_mode_by_shot(self, shot):
        self.play_mode = 1 if shot.nx < 0.5 else 2
        self.reset_round_only()
        self.state = STATE_COUNTDOWN
        self.countdown_start = time.monotonic()

    def schedule_launch(self, now):
        delay = LAUNCH_BASE_DELAY + random.uniform(-LAUNCH_JITTER, LAUNCH_JITTER)
        self.launch_time = now + max(0.0, delay)
        self.state = STATE_WAIT_LAUNCH

    def spawn_clay(self, now):
        w, h = self.s.display_w, self.s.display_h
        x0 = w * 0.5 + random.uniform(-w * 0.03, w * 0.03)
        y0 = h * 0.92

        angle = math.radians(random.uniform(ANGLE_MIN_DEG, ANGLE_MAX_DEG))
        speed = random.uniform(SPEED_MIN, SPEED_MAX)

        vx = speed * math.sin(angle)
        vy = -speed * math.cos(angle)

        self.clay = Clay(x0, y0, vx, vy, self.clay_r)

        # 履歴を初期化し、spawn時点を必ず入れる（即撃ちでも巻き戻し判定できる）
        self._clay_hist.clear()
        self._clay_hist.append((now, float(self.clay.x), float(self.clay.y)))

        # 発射音（クレーが出た瞬間）
        self.play_sound("launch")

    def resolve_shot(self, shot, now_fallback: float):
        if self.clay is None:
            return

        p = self.current_player
        idx = self.shots_used[p]
        if idx >= TOTAL_TARGETS:
            return

        sx = shot.nx * self.s.display_w
        sy = shot.ny * self.s.display_h

        # shot.t が無い/壊れてる場合は now_fallback を使う
        shot_t = getattr(shot, "t", None)
        if shot_t is None:
            shot_t = now_fallback

        # ===== Laser timing =====
        # レーザー検出タイミング補正（秒）
        t_hit = shot_t + self.s.laser_time_offset

        pos = self.clay_pos_at(t_hit)
        if pos is None:
            cx, cy = self.clay.x, self.clay.y
        else:
            cx, cy = pos

        dist = math.hypot(sx - cx, sy - cy)
        hit_r = self.clay.r * HIT_RADIUS_MULT

        if dist <= hit_r:
            self.boxes[p][idx] = True
            self.hits[p] += 1
            self.play_sound("hit")# 割れ音
            self.start_shatter(self.clay.x, self.clay.y)
        else:
            self.boxes[p][idx] = False
            self.play_sound("shot")# 銃声
            self.start_shatter(None, None)

        self.shots_used[p] += 1

    def resolve_miss_timeout(self):
        # 「撃ってない」ので音は鳴らさない
        p = self.current_player
        idx = self.shots_used[p]
        if idx >= TOTAL_TARGETS:
            return
        self.boxes[p][idx] = False
        self.shots_used[p] += 1
        self.start_shatter(None, None)

    def start_shatter(self, x, y):
        now = time.monotonic()
        self.shatter_until = now + 0.35
        self.state = STATE_SHATTER

        self.shatter_particles = []
        if x is not None:
            for _ in range(26):
                ang = random.uniform(0, math.tau)
                spd = random.uniform(120, 520)
                vx = math.cos(ang) * spd
                vy = math.sin(ang) * spd
                self.shatter_particles.append([x, y, vx, vy, now])

        self.clay = None
        self.launch_time = None
        self.current_fixed_box[self.current_player] = -1

    def next_target_or_turn(self, now):
        p = self.current_player

        if self.shots_used[p] >= TOTAL_TARGETS:
            if self.play_mode == 2:
                other = 1 - p
                if self.shots_used[other] < TOTAL_TARGETS:
                    self.current_player = other
                    self.state = STATE_COUNTDOWN
                    self.countdown_start = now
                    return
            self.state = STATE_RESULT
            return

        if self.play_mode == 2:
            other = 1 - p
            if self.shots_used[other] < TOTAL_TARGETS:
                self.current_player = other
                self.state = STATE_COUNTDOWN
                self.countdown_start = now
                return

        self.state = STATE_WAIT_CALL

    def reset_round_only(self):
        self.current_player = 0
        self.shots_used = [0, 0]
        self.hits = [0, 0]
        self.boxes = [[None] * TOTAL_TARGETS, [None] * TOTAL_TARGETS]
        self.current_fixed_box = [-1, -1]

        self.clay = None
        self.launch_time = None
        self.shatter_until = None
        self.shatter_particles = []
        self.last_shots.clear()

        self._last_consumed_shot_id = -1
        self._clay_hist.clear()

    def reset_all(self):
        self.reset_round_only()
        self.state = STATE_SELECT_MODE

    # =========================
    # 描画
    # =========================
    def draw(self):
        w, h = self.s.display_w, self.s.display_h
        self.screen.fill((0,0,0))  #blackscreen
        #self.screen.blit(self.bg_image, (0, 0))

        now = time.monotonic()
        self.last_shots = [s for s in self.last_shots if now - s[2] < 0.8]
        for sx, sy, st in self.last_shots:
            age = now - st
            v = int(255 * (1.0 - age / 0.8))
            v = max(0, min(255, v))
            pygame.draw.circle(self.screen, (v, v, 0), (sx, sy), 8, 1)

        if self.state == STATE_IN_FLIGHT and self.clay is not None:
            dr = self.clay.draw_radius(now)
            cx, cy = int(self.clay.x), int(self.clay.y)
            pygame.draw.circle(self.screen, (0, 0, 0), (cx, cy), dr)
            pygame.draw.circle(self.screen, (100, 100, 100), (cx, cy), dr, 3)

        if self.state == STATE_SHATTER and self.shatter_particles:
            dt = self.clock.get_time() / 1000.0
            for p in self.shatter_particles:
                p[0] += p[2] * dt
                p[1] += p[3] * dt
                p[3] += GRAVITY * 0.35 * dt
                pygame.draw.circle(self.screen, (235, 235, 235), (int(p[0]), int(p[1])), 3)

        if self.state == STATE_SELECT_MODE:
            self.draw_select_mode()
        elif self.state == STATE_COUNTDOWN:
            self.draw_countdown()
        elif self.state in (STATE_WAIT_CALL, STATE_WAIT_LAUNCH, STATE_IN_FLIGHT, STATE_SHATTER):
            self.draw_hud()
            self.draw_boxes()
            self.draw_status_line()
        elif self.state == STATE_RESULT:
            self.draw_result()
            self.draw_boxes(result=True)

        pygame.display.flip()

    def draw_select_mode(self):
        w, h = self.s.display_w, self.s.display_h
        title = self.font.render("TRAP (25 TARGETS)", True, (200, 200, 200))
        self.screen.blit(title, (50, 40))

        sub = self.sub.render("SHOT LEFT: 1P   |   SHOT RIGHT: 2P", True, (150, 150, 150))
        self.screen.blit(sub, (50, 120))

        pygame.draw.rect(self.screen, (60, 60, 60), (0, 0, w // 2, h), 3)
        pygame.draw.rect(self.screen, (60, 60, 60), (w // 2, 0, w // 2, h), 3)

        t1 = self.font.render("1P", True, (0, 255, 120))
        t2 = self.font.render("2P", True, (0, 255, 120))
        self.screen.blit(t1, (w // 4 - t1.get_width() // 2, h // 2 - 60))
        self.screen.blit(t2, (w * 3 // 4 - t2.get_width() // 2, h // 2 - 60))

        guide = self.sub.render("ESC: Quit", True, (150, 150, 150))
        self.screen.blit(guide, (50, h - 60))

    def draw_countdown(self):
        w, h = self.s.display_w, self.s.display_h
        elapsed = time.monotonic() - self.countdown_start

        if self.play_mode == 2:
            name = "Player1" if self.current_player == 0 else "Player2"
            title = self.sub.render("NEXT SHOOTER", True, (180, 180, 180))
            self.screen.blit(title, (50, 40))

            img = self.font_big.render(name, True, (0, 255, 120))
            rect = img.get_rect(center=(w // 2, h // 2))
            self.screen.blit(img, rect)

            small = self.sub.render("GET READY...", True, (150, 150, 150))
            self.screen.blit(small, (50, 120))
            return

        num = 3 - int(elapsed)
        num = max(1, min(3, num))

        title = self.sub.render("READY...", True, (180, 180, 180))
        self.screen.blit(title, (50, 40))

        nimg = self.font_big.render(str(num), True, (0, 255, 120))
        rect = nimg.get_rect(center=(w // 2, h // 2))
        self.screen.blit(nimg, rect)

    def draw_hud(self):
        ptxt = "P1" if self.current_player == 0 else "P2"
        hit = self.hits[self.current_player]
        used = self.shots_used[self.current_player]
        title = self.font.render(f"{ptxt}  HITS: {hit}/{used}", True, (0, 255, 120))
        self.screen.blit(title, (50, 30))

    def draw_status_line(self):
        w, h = self.s.display_w, self.s.display_h
        if self.state == STATE_WAIT_CALL:
            msg = "SHOT TO CALL (target launches ~2s later)"
        elif self.state == STATE_WAIT_LAUNCH:
            msg = "WAITING FOR LAUNCH..."
        elif self.state == STATE_IN_FLIGHT:
            msg = "ONE SHOT ONLY!"
        else:
            msg = ""
        info = self.sub.render(msg + "   ESC: Quit", True, (150, 150, 150))
        self.screen.blit(info, (50, h - 110))

    def draw_boxes(self, result=False):
        w, h = self.s.display_w, self.s.display_h
        margin = 40
        gap = 6

        total_gap = gap * (TOTAL_TARGETS - 1)
        box_w = (w - margin * 2 - total_gap) / TOTAL_TARGETS
        box_w = max(10, box_w)
        box_h = 22

        rows = 2 if self.play_mode == 2 else 1
        base_y = h - 70 if rows == 1 else h - 95

        for row in range(rows):
            y = base_y + row * (box_h + 12)
            player = row

            start_i, end_i = -1, -1
            if self.state in (STATE_WAIT_CALL, STATE_WAIT_LAUNCH) and player == self.current_player:
                p = self.current_player
                start_i = self.shots_used[p]
                end_i = start_i + 1

            fixed = set()
            if player == self.current_player and self.current_fixed_box[player] >= 0:
                fixed.add(self.current_fixed_box[player])

            for i in range(TOTAL_TARGETS):
                x = margin + i * (box_w + gap)
                rect = pygame.Rect(int(x), int(y), int(box_w), int(box_h))
                inner = rect.inflate(-3, -3)

                pygame.draw.rect(self.screen, BOX_BORDER, rect, 2)
                pygame.draw.rect(self.screen, BOX_FILL, inner)

                if i in fixed:
                    if HILITE_FILL_ON:
                        pygame.draw.rect(self.screen, HILITE_FILL, inner)
                    pygame.draw.rect(self.screen, HILITE_BORDER, rect, HILITE_WIDTH)
                elif start_i <= i < end_i:
                    if HILITE_FILL_ON:
                        pygame.draw.rect(self.screen, HILITE_FILL, inner)
                    pygame.draw.rect(self.screen, HILITE_BORDER, rect, HILITE_WIDTH)

                v = self.boxes[player][i]
                if v is True:
                    pygame.draw.rect(self.screen, (0, 255, 120), inner)
                elif v is False:
                    pygame.draw.line(self.screen, (0, 255, 120), inner.topleft, inner.bottomright, 2)
                    pygame.draw.line(self.screen, (0, 255, 120), inner.bottomleft, inner.topright, 2)

    def draw_result(self):
        w, h = self.s.display_w, self.s.display_h
        title = self.font.render("RESULT", True, (200, 200, 200))
        self.screen.blit(title, (50, 40))

        if self.play_mode == 1:
            txt = self.font_big.render(f"{self.hits[0]}/25", True, (0, 255, 120))
            rect = txt.get_rect(center=(w // 2, h // 2))
            self.screen.blit(txt, rect)
        else:
            p1, p2 = self.hits[0], self.hits[1]
            t1 = self.font.render(f"P1: {p1}/25", True, (0, 255, 120))
            t2 = self.font.render(f"P2: {p2}/25", True, (0, 255, 120))
            self.screen.blit(t1, (50, 160))
            self.screen.blit(t2, (50, 240))

            if p1 > p2:
                win = "P1 WINS!"
            elif p2 > p1:
                win = "P2 WINS!"
            else:
                win = "DRAW!"
            wtxt = self.font_big.render(win, True, (0, 255, 120))
            rect = wtxt.get_rect(center=(w // 2, h // 2 + 40))
            self.screen.blit(wtxt, rect)

        guide = self.sub.render("SHOT: Restart   ESC: Quit", True, (150, 150, 150))
        self.screen.blit(guide, (50, h - 60))



Game = TrapGame
