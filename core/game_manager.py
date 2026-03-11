# game_manager.py


import pygame
import random
import math
import time
import cv2

# ==============================
# 難易度プロファイル
# target_r : 的の半径比（min(w,h)基準）
# miss     : 外した時の減点
# t_limit  : 的の制限時間（秒）…これを超えたら減点して的を移動
# timeout  : 的の時間切れ減点
# ==============================
DIFFICULTIES = {
    "level1": {"label": "LEVEL 1", "target_r": 0.055, "miss": 10, "t_limit": 7.0, "timeout": 30},
    "level2": {"label": "LEVEL 2", "target_r": 0.040, "miss": 20, "t_limit": 5.0, "timeout": 50},
    "level3": {"label": "LEVEL 3", "target_r": 0.030, "miss": 30, "t_limit": 4.0, "timeout": 80},
}

# ゲーム全体の制限時間（秒）
GAME_TIME_LIMIT = 30.0


class GameManager:
    def __init__(self, sett):
        self.s = sett
        pygame.init()

        # ---- 音（無くても動く）----
        self.sound_ok = True
        try:
            pygame.mixer.init()
            self.hit_snd = pygame.mixer.Sound("hit.wav")
            self.miss_snd = pygame.mixer.Sound("miss.wav")
            self.hit_snd.set_volume(0.7)
            self.miss_snd.set_volume(0.6)
        except Exception as e:
            print(f"[WARN] mixer init/load failed: {e}")
            self.sound_ok = False
            self.hit_snd = None
            self.miss_snd = None

        # ---- 画面 ----
        self.screen = pygame.display.set_mode((self.s.display_w, self.s.display_h), pygame.FULLSCREEN)
        pygame.display.set_caption("Laser Shooting Game")
        self.clock = pygame.time.Clock()

        # ---- フォント ----
        self.font_big = pygame.font.SysFont("Arial", 140, bold=True)
        self.font = pygame.font.SysFont("Arial", 80, bold=True)
        self.sub_font = pygame.font.SysFont("Arial", 40)

        # ---- 状態 ----
        # SELECT -> COUNTDOWN -> PLAY -> RESULT
        self.state = "SELECT"

        self.selected = None  # "level1/2/3"
        self.countdown_start = None

        self.game_start_time = None
        self.score = 0  # マイナスOK

        self.last_shots = []  # 弾痕: [(px, py, timestamp)]
        self.target = None
        self.target_spawn_time = None

        # 難易度パラメータ（選択後に適用）
        self.diff_label = ""
        self.target_radius = 0.04
        self.miss_penalty = 20
        self.target_time_limit = 5.0
        self.timeout_penalty = 50

        # 最初は選択画面なので target は出さない
        # self.spawn_target() は PLAY に入った瞬間に呼ぶ

    # ------------------------------
    # 難易度適用
    # ------------------------------
    def apply_difficulty(self, key: str):
        d = DIFFICULTIES[key]
        self.selected = key
        self.diff_label = d["label"]
        self.target_radius = float(d["target_r"])
        self.miss_penalty = int(d["miss"])
        self.target_time_limit = float(d["t_limit"])
        self.timeout_penalty = int(d["timeout"])
        print(f"[DIFF] {key} -> r={self.target_radius}, miss=-{self.miss_penalty}, "
              f"t_limit={self.target_time_limit}s, timeout=-{self.timeout_penalty}")

    # ------------------------------
    # 的生成
    # ------------------------------
    def spawn_target(self):
        nx = random.uniform(0.1, 0.9)
        ny = random.uniform(0.1, 0.9)
        self.target = {"nx": nx, "ny": ny, "r": self.target_radius}
        self.target_spawn_time = time.time()

    # ------------------------------
    # 弾痕追加（共通）
    # ------------------------------
    def add_shot_mark(self, shot):
        px = int(shot.nx * self.s.display_w)
        py = int(shot.ny * self.s.display_h)
        self.last_shots.append([px, py, time.time()])
        if len(self.last_shots) > 200:
            self.last_shots = self.last_shots[-200:]

    # ------------------------------
    # ショットで難易度選択（SELECT状態）
    # 左1/3=level1, 中1/3=level2, 右1/3=level3
    # ------------------------------
    def select_by_shot(self, shot):
        if shot is None:
            return False

        nx = shot.nx
        if nx < 1/3:
            key = "level1"
        elif nx < 2/3:
            key = "level2"
        else:
            key = "level3"

        self.apply_difficulty(key)
        # 難易度決定＝ゲーム開始準備 → カウントダウンへ
        self.state = "COUNTDOWN"
        self.countdown_start = time.time()

        # 見た目をリセット
        self.score = 0
        self.last_shots.clear()
        self.target = None
        self.target_spawn_time = None
        return True

    # ------------------------------
    # 命中判定（PLAY状態のみ）
    # ------------------------------
    def check_hit(self, shot):
        tx = self.target["nx"] * self.s.display_w
        ty = self.target["ny"] * self.s.display_h
        sx = shot.nx * self.s.display_w
        sy = shot.ny * self.s.display_h

        dist_px = math.hypot(sx - tx, sy - ty)

        base = min(self.s.display_w, self.s.display_h)
        tr_px = self.target["r"] * base

        if dist_px < tr_px:
            self.score += 100
            if self.sound_ok and self.hit_snd:
                self.hit_snd.play()
            self.spawn_target()
            return True
        else:
            self.score -= self.miss_penalty
            if self.sound_ok and self.miss_snd:
                self.miss_snd.play()
            return False

    # ------------------------------
    # 的の時間切れ（PLAY状態のみ）
    # ------------------------------
    def handle_target_timeout(self):
        if self.target_spawn_time is None:
            return
        if time.time() - self.target_spawn_time > self.target_time_limit:
            self.score -= self.timeout_penalty
            if self.sound_ok and self.miss_snd:
                self.miss_snd.play()
            self.spawn_target()

    # ------------------------------
    # メインループ（main.py から呼ぶ）
    # ------------------------------
    def run(self, picam2, engine):
        print("--- GameManager.run() ---")

        while True:
            if not self.handle_events():
                break

            # カメラ取得（常時。選択画面でもレーザー入力を拾うため）
            frame = picam2.capture_array()
            frame = cv2.flip(frame, -1)

            shot = engine.get_shot_data(frame, now=time.monotonic())

            # 弾痕は常に残してOK（選択画面でも雰囲気出る）
            if shot:
                self.add_shot_mark(shot)

            # ----- 状態ごとの処理 -----
            if self.state == "SELECT":
                # ショットしたら難易度決定
                self.select_by_shot(shot)

            elif self.state == "COUNTDOWN":
                # 3秒カウント（3,2,1）
                elapsed = time.time() - self.countdown_start
                if elapsed >= 3.0:
                    # 本戦スタート
                    self.state = "PLAY"
                    self.game_start_time = time.time()
                    self.score = 0  # 本戦開始でスコア確定リセット（要件通り）
                    self.last_shots.clear()
                    self.spawn_target()

            elif self.state == "PLAY":
                # ショットがあれば判定
                if shot and self.target is not None:
                    self.check_hit(shot)

                # 的の時間切れ
                self.handle_target_timeout()

                # ゲーム時間切れ
                remaining = GAME_TIME_LIMIT - (time.time() - self.game_start_time)
                if remaining <= 0:
                    self.state = "RESULT"

            elif self.state == "RESULT":
                # RESULT中：ショットで再スタート（選択画面へ）
                if shot:
                    self.state = "SELECT"
                    self.selected = None
                    self.countdown_start = None
                    self.game_start_time = None
                    self.target = None
                    self.target_spawn_time = None
                    self.last_shots.clear()
                    # スコアは表示のため残すが、次の開始で0にする
                    # self.score = 0  # ←SELECTに入った時点でクリアするならここでもOK

            # 描画
            self.draw()

            self.clock.tick(60)

    # ------------------------------
    # 描画
    # ------------------------------
    def draw(self):
        self.screen.fill((0, 0, 0))

        # 弾痕（常時描画）
        now = time.time()
        self.last_shots = [s for s in self.last_shots if now - s[2] < 1.2]
        for sx, sy, stime in self.last_shots:
            age = now - stime
            color_val = int(255 * (1.0 - age / 1.2))
            color_val = max(0, min(255, color_val))
            size = 10
            pygame.draw.line(self.screen, (color_val, color_val, 0),
                             (sx - size, sy - size), (sx + size, sy + size), 2)
            pygame.draw.line(self.screen, (color_val, color_val, 0),
                             (sx + size, sy - size), (sx - size, sy + size), 2)

        # 状態別UI
        if self.state == "SELECT":
            self.draw_select()

        elif self.state == "COUNTDOWN":
            self.draw_countdown()

        elif self.state == "PLAY":
            self.draw_play()

        elif self.state == "RESULT":
            self.draw_result()

        pygame.display.flip()

    def draw_select(self):
        w, h = self.s.display_w, self.s.display_h

        # 3エリア表示
        third = w // 3
        # 枠線（色固定はOK）
        pygame.draw.rect(self.screen, (60, 60, 60), (0, 0, third, h), 4)
        pygame.draw.rect(self.screen, (60, 60, 60), (third, 0, third, h), 4)
        pygame.draw.rect(self.screen, (60, 60, 60), (third * 2, 0, third, h), 4)

        t = self.font.render("SHOT TO SELECT DIFFICULTY", True, (200, 200, 200))
        self.screen.blit(t, (50, 40))

        # ラベル
        l1 = self.font.render("LEVEL 1", True, (0, 255, 120))
        l2 = self.font.render("LEVEL 2", True, (0, 255, 120))
        l3 = self.font.render("LEVEL 3", True, (0, 255, 120))

        self.screen.blit(l1, (third * 0 + 60, h // 2 - 60))
        self.screen.blit(l2, (third * 1 + 60, h // 2 - 60))
        self.screen.blit(l3, (third * 2 + 60, h // 2 - 60))

        guide = self.sub_font.render("ESC: Quit", True, (150, 150, 150))
        self.screen.blit(guide, (50, h - 60))

    def draw_countdown(self):
        w, h = self.s.display_w, self.s.display_h
        elapsed = time.time() - self.countdown_start
        # 0-1s:3, 1-2s:2, 2-3s:1
        num = 3 - int(elapsed)
        num = max(1, min(3, num))

        title = self.sub_font.render(f"{self.diff_label}  STARTING...", True, (180, 180, 180))
        self.screen.blit(title, (50, 40))

        nimg = self.font_big.render(str(num), True, (0, 255, 120))
        rect = nimg.get_rect(center=(w // 2, h // 2))
        self.screen.blit(nimg, rect)

    def draw_play(self):
        # 的
        base = min(self.s.display_w, self.s.display_h)

        if self.target is not None:
            tx = int(self.target["nx"] * self.s.display_w)
            ty = int(self.target["ny"] * self.s.display_h)
            tr = int(self.target["r"] * base)

            pygame.draw.circle(self.screen, (0, 200, 0), (tx, ty), tr)
            pygame.draw.circle(self.screen, (0, 0, 0), (tx, ty), int(tr * 0.95))

            line_len = int(tr * 0.5)
            pygame.draw.line(self.screen, (150, 150, 150), (tx - line_len, ty), (tx + line_len, ty), 1)
            pygame.draw.line(self.screen, (150, 150, 150), (tx, ty - line_len), (tx, ty + line_len), 1)

        # スコア＆残り時間（ゲーム全体）
        remain_game = max(0.0, GAME_TIME_LIMIT - (time.time() - self.game_start_time))
        score_img = self.font.render(f"SCORE: {self.score}", True, (0, 255, 120))
        self.screen.blit(score_img, (50, 40))

        info = self.sub_font.render(
            f"{self.diff_label}  GAME TIME: {remain_game:0.1f}s   ESC:Quit",
            True, (150, 150, 150)
        )
        self.screen.blit(info, (50, self.s.display_h - 60))

        # 的の残り時間（小さく右上）
        if self.target_spawn_time is not None:
            remain_target = max(0.0, self.target_time_limit - (time.time() - self.target_spawn_time))
            tinfo = self.sub_font.render(f"TARGET: {remain_target:0.1f}s", True, (150, 150, 150))
            self.screen.blit(tinfo, (self.s.display_w - 320, 50))

    def draw_result(self):
        w, h = self.s.display_w, self.s.display_h
        title = self.font.render("TIME UP!", True, (200, 200, 200))
        self.screen.blit(title, (50, 40))

        score_img = self.font_big.render(str(self.score), True, (0, 255, 120))
        rect = score_img.get_rect(center=(w // 2, h // 2))
        self.screen.blit(score_img, rect)

        guide = self.sub_font.render("SHOT: Restart   ESC: Quit", True, (150, 150, 150))
        self.screen.blit(guide, (50, h - 60))

    # ------------------------------
    # 入力
    # ------------------------------
    def handle_events(self):
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                return False
            if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                return False
        return True
