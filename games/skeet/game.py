# games/skeet/game.py

import pygame
import random
import math
import time
import cv2
from collections import deque
from core.base_game import BaseGame

TOTAL_TARGETS = 25

BOX_GROUP_GAP_SCALE = 3.2

LAUNCH_BASE_DELAY = 0.35
LAUNCH_JITTER = 0.15

GRAVITY = 200.0
SPEED_MIN = 1000.0
SPEED_MAX = 1200.0

LAUNCH_Y_RATIO = 0.62
HIGH_POS = (0.07, LAUNCH_Y_RATIO)
LOW_POS  = (0.93, LAUNCH_Y_RATIO)

CLAY_RADIUS_RATIO = 0.022
CLAY_DRAW_SCALE_START = 1.35
CLAY_DRAW_SCALE_END = 1.2

HIT_RADIUS_MULT = 1.5

MAX_SHOTS_PER_SINGLE = 2
MAX_SHOTS_PER_DOUBLE_EVENT = 2

BOX_BORDER = (0, 255, 120)
BOX_FILL = (0, 0, 0)

STATE_SELECT_MODE = "SELECT_MODE"
STATE_COUNTDOWN   = "COUNTDOWN"
STATE_WAIT_CALL   = "WAIT_CALL"
STATE_WAIT_LAUNCH = "WAIT_LAUNCH"
STATE_IN_FLIGHT   = "IN_FLIGHT"
STATE_SHATTER     = "SHATTER"
STATE_RESULT      = "RESULT"

DRAG_PER_SEC = 0.55

HILITE_BORDER = (220, 220, 220)
HILITE_WIDTH  = 4
HILITE_FILL   = (25, 25, 25)
HILITE_FILL_ON = True

PLAYER_BANNER_SEC = 2.0
COUNTDOWN_SEC_1P = 3.0
SELECT_INPUT_LOCK_SEC = 1.2  # 起動直後/画面遷移直後の誤ショット対策




def build_events_24():
    ev = []
    for st in (1, 2):
        ev.append({"station": st, "clays": ("H",), "is_double": False})
        ev.append({"station": st, "clays": ("L",), "is_double": False})
        ev.append({"station": st, "clays": ("H", "L"), "is_double": True})
    for st in (3, 4, 5):
        ev.append({"station": st, "clays": ("H",), "is_double": False})
        ev.append({"station": st, "clays": ("L",), "is_double": False})
    for st in (6, 7):
        ev.append({"station": st, "clays": ("H",), "is_double": False})
        ev.append({"station": st, "clays": ("L",), "is_double": False})
        ev.append({"station": st, "clays": ("L", "H"), "is_double": True})
    ev.append({"station": 8, "clays": ("H",), "is_double": False})
    ev.append({"station": 8, "clays": ("L",), "is_double": False})
    return ev


EVENTS_24 = build_events_24()


class Clay:
    def __init__(self, station, tag, x, y, vx, vy, r, box_index):
        self.station = station
        self.tag = tag
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.r = r
        self.box_index = box_index

        self.spawn_t = time.monotonic()
        self.alive = True
        self.resolved = False
        self.shots_used = 0

    def update(self, dt):
        factor = max(0.0, 1.0 - DRAG_PER_SEC * dt)
        self.vx *= factor
        self.vy *= factor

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


class SkeetGame(BaseGame):
    REQUIRES_CALIBRATION = True
    REQUIRES_LASER_ENGINE = True
    WINDOW_TITLE = "Skeet (25 targets)"
        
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

        self.current_player = 0
        self.next_box = [0, 0]
        self.hits = [0, 0]
        self.boxes = [[None] * TOTAL_TARGETS, [None] * TOTAL_TARGETS]

        self.first_miss_def = [None, None]
        self.event_index = [0, 0]

        self.pending_event = None
        self.launch_time = None
        self.clays = []
        self.current_event_boxes = [[], []]
        self.event_shots_used = 0

        self.shatter_until = None
        self.shatter_particles = []

        self.last_shots = []

        base = min(self.s.display_w, self.s.display_h)
        self.clay_r = int(base * CLAY_RADIUS_RATIO)

        self._last_consumed_shot_id = -1

        # --- クレー位置履歴（shot.t で巻き戻して判定する） ---
        self._clay_hist = {}  # key: id(clay) -> deque[(t, x, y)]
        self._hist_maxlen = 240  # 60fps想定で約4秒
        
               
        

    def run(self, picam2, engine):
        while True:
            if not self.handle_common_events():
                break

            frame = cv2.flip(picam2.capture_array(), -1)
            now = time.monotonic()

            shot = engine.get_shot_data(frame, now=now)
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
                if self.play_mode == 1:
                    if now - self.countdown_start >= COUNTDOWN_SEC_1P:
                        self.state = STATE_WAIT_CALL
                else:
                    if now - self.countdown_start >= PLAYER_BANNER_SEC:
                        self.state = STATE_WAIT_CALL

            elif self.state == STATE_WAIT_CALL:
                self.clock.tick(60)
                if shot_ok:
                    self.play_sound("set")
                    self.schedule_launch(now)

            elif self.state == STATE_WAIT_LAUNCH:
                self.clock.tick(60)
                if now >= self.launch_time:
                    self.spawn_event(now)
                    self.state = STATE_IN_FLIGHT

            elif self.state == STATE_IN_FLIGHT:
                dt = self.clock.tick(60) / 1000.0
                for c in self.clays:
                    if c.alive:
                        c.update(dt)

                # ★履歴は「更新後の座標」に「更新後の時刻」を付ける
                now2 = time.monotonic()
                for c in self.clays:
                    dq = self._clay_hist.get(id(c))
                    if dq is not None and c.alive and not c.resolved:
                        dq.append((now2, float(c.x), float(c.y)))

                if shot_ok:
                    self.resolve_shot(shot, now2)

                w, h = self.s.display_w, self.s.display_h
                for c in self.clays:
                    if c.alive and not c.resolved and c.is_offscreen(w, h):
                        self.resolve_clay(c, hit=False)

                if self.all_resolved():
                    self.state = STATE_SHATTER
                    self.shatter_until = now2 + 0.20
                    self.current_event_boxes[self.current_player] = []

            elif self.state == STATE_SHATTER:
                self.clock.tick(60)
                if now >= self.shatter_until:
                    self.advance_or_turn(now)

            elif self.state == STATE_RESULT:
                self.clock.tick(60)
                if shot_ok:
                    self.reset_all()

            self.draw(now)

    def select_mode_by_shot(self, shot):
        self.play_mode = 1 if shot.nx < 0.5 else 2
        self.reset_round_only()
        self.state = STATE_COUNTDOWN
        self.countdown_start = time.monotonic()

    def schedule_launch(self, now):
        p = self.current_player
        if self.next_box[p] >= TOTAL_TARGETS:
            return

        self.pending_event = self.get_next_event_def(p)

        delay = LAUNCH_BASE_DELAY + random.uniform(-LAUNCH_JITTER, LAUNCH_JITTER)
        self.launch_time = now + max(0.0, delay)
        self.state = STATE_WAIT_LAUNCH

    def get_next_event_def(self, p):
        if self.event_index[p] < len(EVENTS_24):
            return EVENTS_24[self.event_index[p]]

        fm = self.first_miss_def[p]
        if fm is None:
            station, tag = 8, "L"
        else:
            station, tag = fm["station"], fm["tag"]

        return {"station": station, "clays": (tag,), "is_double": False, "is_option": True}

    def get_next_event_size(self, p: int) -> int:
        used = self.next_box[p]
        if used >= TOTAL_TARGETS:
            return 0
        if used < 24 and self.event_index[p] < len(EVENTS_24):
            ev = EVENTS_24[self.event_index[p]]
            return 2 if ev.get("is_double") else 1
        return 1

    def spawn_event(self, now):
        p = self.current_player
        ev = self.pending_event
        self.pending_event = None
        self.launch_time = None

        self.clays = []
        self.event_shots_used = 0
        station = ev["station"]
        tags = ev["clays"]

        if self.event_index[p] < len(EVENTS_24):
            self.event_index[p] += 1

        for tag in tags:
            if self.next_box[p] >= TOTAL_TARGETS:
                break
            box_i = self.next_box[p]
            self.next_box[p] += 1

            x0, y0, vx0, vy0 = self.make_initial_motion(tag)
            self.clays.append(Clay(station, tag, x0, y0, vx0, vy0, self.clay_r, box_i))

        self.current_event_boxes[p] = [c.box_index for c in self.clays]

        # 履歴を初期化し、spawn時点の座標を必ず1個入れる（初速ショットでも巻き戻し判定できる）
        self._clay_hist = {id(c): deque(maxlen=self._hist_maxlen) for c in self.clays}
        for c in self.clays:
            self._clay_hist[id(c)].append((now, float(c.x), float(c.y)))

        self.play_sound("launch")
         

    def make_initial_motion(self, tag):
        w, h = self.s.display_w, self.s.display_h

        if tag == "H":
            x0 = w * HIGH_POS[0]
            y0 = h * HIGH_POS[1]
            dir_sign = +1.0
        else:
            x0 = w * LOW_POS[0]
            y0 = h * LOW_POS[1]
            dir_sign = -1.0

        speed = random.uniform(SPEED_MIN, SPEED_MAX)
        vx0 = dir_sign * speed
        vy0 = random.uniform(-630.0, -140.0)
        return x0, y0, vx0, vy0

    def _pos_at(self, clay: Clay, t: float):
        dq = self._clay_hist.get(id(clay))
        if not dq:
            return None
        # いちばん近い時刻の座標を返す（補間なし）
        tt, x, y = min(dq, key=lambda e: abs(e[0] - t))
        return x, y

    def resolve_shot(self, shot, now_fallback: float):
        w, h = self.s.display_w, self.s.display_h
        sx = shot.nx * w
        sy = shot.ny * h

        alive = [c for c in self.clays if c.alive and not c.resolved]
        if not alive:
            return

        # shot.t が無い/壊れてる場合は now_fallback を使う
        shot_t = getattr(shot, "t", None)
        if shot_t is None:
            shot_t = now_fallback

        # ===== Laser timing =====
        # レーザー検出タイミング補正（秒）
        t_hit = shot_t + self.s.laser_time_offset

        def dist_at_time(c: Clay):
            pos = self._pos_at(c, t_hit)
            if pos is None:
                cx, cy = c.x, c.y
            else:
                cx, cy = pos
            return math.hypot(sx - cx, sy - cy)

        target = min(alive, key=dist_at_time)

        pos = self._pos_at(target, t_hit)
        if pos is None:
            tx, ty = target.x, target.y
        else:
            tx, ty = pos

        dist = math.hypot(sx - tx, sy - ty)
        hit_r = target.r * HIT_RADIUS_MULT

        is_double_event = (len(self.clays) == 2)

        if is_double_event:
            self.event_shots_used += 1
            if dist <= hit_r:
                self.resolve_clay(target, hit=True)
            else:
                self.play_sound("shot") # 銃声（外れショット）

            if self.event_shots_used >= MAX_SHOTS_PER_DOUBLE_EVENT:
                for c in self.clays:
                    if not c.resolved:
                        self.resolve_clay(c, hit=False)

        else:
            target.shots_used += 1
            if dist <= hit_r:
                self.resolve_clay(target, hit=True)
            else:
                self.play_sound("shot")# 銃声（外れショット）
                if target.shots_used >= MAX_SHOTS_PER_SINGLE:
                    self.resolve_clay(target, hit=False)

    def resolve_clay(self, clay: Clay, hit: bool):
        if clay.resolved:
            return

        p = self.current_player
        clay.resolved = True
        clay.alive = False

        self.boxes[p][clay.box_index] = hit

        if hit:
            self.hits[p] += 1
            self.play_sound("hit")# 割れ音
            self.start_shatter(clay.x, clay.y)
        else:
            if self.first_miss_def[p] is None:
                self.first_miss_def[p] = {"station": clay.station, "tag": clay.tag}
            # 外れ確定は音なし

    def all_resolved(self):
        return all(c.resolved for c in self.clays)

    def advance_or_turn(self, now):
        p = self.current_player

        if self.next_box[p] >= TOTAL_TARGETS:
            if self.play_mode == 2:
                other = 1 - p
                if self.next_box[other] >= TOTAL_TARGETS:
                    self.state = STATE_RESULT
                    return
                self.current_player = other
                self.state = STATE_COUNTDOWN
                self.countdown_start = now
                self.clays = []
                self.shatter_particles = []
                return

            self.state = STATE_RESULT
            return

        if self.play_mode == 2:
            other = 1 - p
            if self.next_box[other] < TOTAL_TARGETS:
                self.current_player = other
                self.state = STATE_COUNTDOWN
                self.countdown_start = now
                self.clays = []
                self.shatter_particles = []
                return

        self.clays = []
        self.shatter_particles = []
        self.state = STATE_WAIT_CALL

    def start_shatter(self, x, y):
        if x is None:
            return
        self.shatter_particles = []
        now = time.monotonic()
        for _ in range(22):
            ang = random.uniform(0, math.tau)
            spd = random.uniform(160, 520)
            vx = math.cos(ang) * spd
            vy = math.sin(ang) * spd
            self.shatter_particles.append([x, y, vx, vy, now])

    def reset_round_only(self):
        self.current_player = 0
        self.next_box = [0, 0]
        self.hits = [0, 0]
        self.boxes = [[None] * TOTAL_TARGETS, [None] * TOTAL_TARGETS]
        self.first_miss_def = [None, None]
        self.event_index = [0, 0]

        self.pending_event = None
        self.launch_time = None
        self.clays = []
        self.event_shots_used = 0

        self.shatter_until = None
        self.shatter_particles = []
        self.last_shots.clear()
        self.current_event_boxes = [[], []]

        self._last_consumed_shot_id = -1
        self._clay_hist = {}

    def reset_all(self):
        self.play_mode = 1
        self.reset_round_only()
        self.state = STATE_SELECT_MODE

    def draw(self, now):
        w, h = self.s.display_w, self.s.display_h
        self.screen.fill((0,0,0))  #blackscreen
        #self.screen.blit(self.bg_image, (0, 0))

        self.last_shots = [s for s in self.last_shots if now - s[2] < 0.7]
        for sx, sy, st in self.last_shots:
            age = now - st
            v = int(220 * (1.0 - age / 0.7))
            v = max(0, min(220, v))
            pygame.draw.circle(self.screen, (v, v, v), (sx, sy), 7, 1)

        if self.state == STATE_IN_FLIGHT:
            for c in self.clays:
                if not c.alive or c.resolved:
                    continue
                dr = c.draw_radius(now)
                cx, cy = int(c.x), int(c.y)
                pygame.draw.circle(self.screen, (0, 0, 0), (cx, cy), dr)
                pygame.draw.circle(self.screen, (170, 170, 170), (cx, cy), dr, 3)

        if self.shatter_particles:
            dt = self.clock.get_time() / 1000.0
            for p in self.shatter_particles:
                p[0] += p[2] * dt
                p[1] += p[3] * dt
                p[3] += GRAVITY * 0.35 * dt
                pygame.draw.circle(self.screen, (245, 245, 245), (int(p[0]), int(p[1])), 3)

        if self.state == STATE_SELECT_MODE:
            self.draw_select_mode()
        elif self.state == STATE_COUNTDOWN:
            self.draw_countdown(now)
        elif self.state in (STATE_WAIT_CALL, STATE_WAIT_LAUNCH, STATE_IN_FLIGHT, STATE_SHATTER):
            self.draw_hud()
            self.draw_boxes()
            self.draw_status()
        elif self.state == STATE_RESULT:
            self.draw_result()
            self.draw_boxes(result=True)

        pygame.display.flip()

    # --- 以下UI（元のまま） ---
    def draw_select_mode(self):
        w, h = self.s.display_w, self.s.display_h
        title = self.font.render("SKEET (25 TARGETS)", True, (200, 200, 200))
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

    def draw_countdown(self, now):
        w, h = self.s.display_w, self.s.display_h

        if self.play_mode == 2:
            ptxt = "PLAYER 1" if self.current_player == 0 else "PLAYER 2"
            title = self.sub.render("NEXT SHOOTER", True, (180, 180, 180))
            self.screen.blit(title, (50, 40))

            big = self.font_big.render(ptxt, True, (0, 255, 120))
            rect = big.get_rect(center=(w // 2, h // 2))
            self.screen.blit(big, rect)

            hint = self.sub.render("GET READY...", True, (150, 150, 150))
            self.screen.blit(hint, (50, 105))
            return

        elapsed = now - self.countdown_start
        num = 3 - int(elapsed)
        num = max(1, min(3, num))

        title = self.sub.render("READY...", True, (180, 180, 180))
        self.screen.blit(title, (50, 40))

        nimg = self.font_big.render(str(num), True, (0, 255, 120))
        rect = nimg.get_rect(center=(w // 2, h // 2))
        self.screen.blit(nimg, rect)

    def draw_hud(self):
        p = self.current_player
        ptxt = "P1" if p == 0 else "P2"
        hit = self.hits[p]
        used = self.next_box[p]
        title = self.font.render(f"{ptxt}  HITS: {hit}/{used}", True, (0, 255, 120))
        self.screen.blit(title, (50, 30))

        info = ""
        if used < 24:
            ev = EVENTS_24[self.event_index[p]] if self.event_index[p] < len(EVENTS_24) else None
            if ev:
                st = ev["station"]
                if ev["is_double"]:
                    info = f"NEXT: STATION {st}  DOUBLE ({ev['clays'][0]}->{ev['clays'][1]})"
                else:
                    info = f"NEXT: STATION {st}  SINGLE ({ev['clays'][0]})"
        elif used == 24:
            info = "NEXT: 25th OPTION (repeat first miss, or Station8 Low if clean)"
        else:
            info = "DONE"

        t = self.sub.render(info, True, (150, 150, 150))
        self.screen.blit(t, (50, 105))

    def draw_status(self):
        w, h = self.s.display_w, self.s.display_h
        if self.state == STATE_WAIT_CALL:
            msg = "SHOT TO CALL"
        elif self.state == STATE_WAIT_LAUNCH:
            msg = "WAITING LAUNCH..."
        elif self.state == STATE_IN_FLIGHT:
            msg = "SINGLE: up to 2 shots | DOUBLE: 2 shots total"
        else:
            msg = ""
        info = self.sub.render(msg + "   ESC: Quit", True, (150, 150, 150))
        self.screen.blit(info, (50, h - 110))

    def draw_boxes(self, result=False):
        w, h = self.s.display_w, self.s.display_h
        margin = 40

        gap = int(6 * 1.0)
        group_gap = int(gap * BOX_GROUP_GAP_SCALE)

        boundaries = set()
        acc = 0
        for ev in EVENTS_24:
            n = 2 if ev.get("is_double") else 1
            acc += n
            if 0 < acc < TOTAL_TARGETS:
                boundaries.add(acc)

        extra = (group_gap - gap) * len(boundaries)
        total_gap = gap * (TOTAL_TARGETS - 1) + extra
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
                start_i = self.next_box[p]
                n = self.get_next_event_size(p)
                end_i = start_i + n

            fixed_set = set()
            if player == self.current_player:
                fixed_set = set(self.current_event_boxes[self.current_player])

            x = margin
            for i in range(TOTAL_TARGETS):
                if i in boundaries:
                    x += (group_gap - gap)

                rect = pygame.Rect(int(x), int(y), int(box_w), int(box_h))
                inner = rect.inflate(-3, -3)

                pygame.draw.rect(self.screen, BOX_BORDER, rect, 2)
                pygame.draw.rect(self.screen, BOX_FILL, inner)

                if i in fixed_set:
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

                x += box_w + gap

    def draw_result(self):
        w, h = self.s.display_w, self.s.display_h
        title = self.font.render("RESULT", True, (200, 200, 200))
        self.screen.blit(title, (50, 40))

        if self.play_mode == 1:
            txt = self.font_big.render(f"{self.hits[0]}/25", True, (0, 255, 120))
            rect = txt.get_rect(center=(w // 2, h // 2))
            self.screen.blit(txt, rect)
        else:
            p1 = self.hits[0]
            p2 = self.hits[1]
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




Game = SkeetGame
