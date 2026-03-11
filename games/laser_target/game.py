import cv2
import numpy as np
import time
import math

from core.base_game import BaseGame

# =========================
# Laser Target Game
# - shot.nx / shot.ny はディスプレイ正規化(0..1)
# - 音:
#   shot.wav  = 銃声（ショット瞬間）
#   hit.wav   = ヒット演出（点が入った時）
#   reset.wav = リセット
# =========================

RING_COUNT = 10
MAX_HITS = 10

STATE_SELECT_MODE = "SELECT_MODE"
STATE_BANNER = "BANNER"
STATE_PLAY = "PLAY"
STATE_RESULT = "RESULT"

PLAYER_BANNER_SEC = 2.0


class LaserTargetGame(BaseGame):
    REQUIRES_CALIBRATION = True
    REQUIRES_LASER_ENGINE = True
    WINDOW_TITLE = "Laser Target"

    def __init__(self, sett, sound=None):
        super().__init__(sett, sound)

        self.load_sounds([
            ("shot", "shot.wav", 0.7),
            ("hit", "hit.wav", 0.7),
            ("reset", "reset.wav", 0.7),
        ])

        self.CENTER_X = self.s.display_w // 2
        self.CENTER_Y = self.s.display_h // 2
        self.MAX_RADIUS = int(min(self.s.display_w, self.s.display_h) * 0.37)

        self.trail_canvas = np.zeros((self.s.display_h, self.s.display_w, 3), dtype=np.uint8)

        self.play_mode = 1
        self.state = STATE_SELECT_MODE

        self.hit_scores = {1: [], 2: []}
        self.total_score = {1: 0, 2: 0}
        self.hit_count = {1: 0, 2: 0}
        self.current_player = 1
        self.game_finished = False

        self.win_name = "Laser Target"

        # 二重消費防止
        self._last_consumed_shot_id = -1

        # バナー制御
        self.banner_until = 0.0
        self.banner_text = ""

    # -------------------------
    # 描画系
    # -------------------------
    def draw_target(self, img):
        step = self.MAX_RADIUS // RING_COUNT
        for i in range(RING_COUNT):
            r = (i + 1) * step
            cv2.circle(img, (self.CENTER_X, self.CENTER_Y), r, (255, 255, 255), 1)
            score = RING_COUNT - i
            cv2.putText(
                img,
                str(score),
                (self.CENTER_X, self.CENTER_Y - r + 25),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (150, 150, 150),
                1,
            )

    def calc_score(self, x, y):
        dist = math.hypot(x - self.CENTER_X, y - self.CENTER_Y)
        step = self.MAX_RADIUS / RING_COUNT
        score = int(RING_COUNT - dist // step)
        return max(0, min(10, score))

    def draw_hit_table(self, img, player):
        cell_h = 40
        y_base = 120

        if player == 1:
            x_base = 50
            color = (0, 255, 0)
        else:
            x_base = self.s.display_w - 250
            color = (0, 150, 255)

        cv2.putText(img, f"PLAYER {player}", (x_base, 80),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, color, 3)

        for i in range(MAX_HITS + 1):
            y = y_base + i * cell_h
            cv2.line(img, (x_base, y), (x_base + 200, y), (255, 255, 255), 2)

        for j in range(3):
            x = x_base + j * 100
            cv2.line(img, (x, y_base), (x, y_base + MAX_HITS * cell_h), (255, 255, 255), 2)

        for i in range(MAX_HITS):
            cv2.putText(img, str(i + 1),
                        (x_base + 30, y_base + i * cell_h + 28),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)

            if i < len(self.hit_scores[player]):
                cv2.putText(img, str(self.hit_scores[player][i]),
                            (x_base + 130, y_base + i * cell_h + 28),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)

        total = self.total_score[player]
        total_y = y_base + MAX_HITS * cell_h + 50
        cv2.putText(img, f"TOTAL : {total}", (x_base, total_y),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, color, 3)

    def reset_game(self):
        self.trail_canvas[:] = 0
        self.hit_scores = {1: [], 2: []}
        self.total_score = {1: 0, 2: 0}
        self.hit_count = {1: 0, 2: 0}
        self.current_player = 1
        self.game_finished = False
        self._last_consumed_shot_id = -1

    def start_player_banner(self, player: int, now: float):
        self.banner_text = f"PLAYER {player}"
        self.banner_until = now + PLAYER_BANNER_SEC
        self.state = STATE_BANNER

    # -------------------------
    # 状態：最初のモード選択
    # -------------------------
    def handle_select_mode(self, shot, now):
        self.play_sound("shot")

        self.play_mode = 1 if shot.nx < 0.5 else 2
        self.reset_game()

        if self.play_mode == 2:
            self.start_player_banner(1, now)
        else:
            self.state = STATE_PLAY

    # -------------------------
    # 1回の命中処理
    # -------------------------
    def apply_shot(self, dx, dy, now):
        self.play_sound("shot")

        player = self.current_player
        score = self.calc_score(dx, dy)

        self.total_score[player] += score
        self.hit_count[player] += 1
        self.hit_scores[player].append(score)

        color = (0, 255, 0) if player == 1 else (255, 0, 0)
        cv2.circle(self.trail_canvas, (dx, dy), 8, color, -1)

        if score > 0:
            self.play_sound("hit")

        if self.play_mode == 1:
            if self.hit_count[1] >= MAX_HITS:
                self.game_finished = True
                self.state = STATE_RESULT
        else:
            if self.hit_count[1] >= MAX_HITS and self.hit_count[2] >= MAX_HITS:
                self.game_finished = True
                self.state = STATE_RESULT
            else:
                prev = self.current_player
                if self.current_player == 1 and self.hit_count[2] < MAX_HITS:
                    self.current_player = 2
                elif self.current_player == 2 and self.hit_count[1] < MAX_HITS:
                    self.current_player = 1

                if self.current_player != prev:
                    self.start_player_banner(self.current_player, now)

    # -------------------------
    # メイン
    # -------------------------
    def run(self, picam2, engine):
        cv2.namedWindow(self.win_name, cv2.WND_PROP_FULLSCREEN)
        cv2.setWindowProperty(self.win_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)

        try:
            while True:
                frame = cv2.flip(picam2.capture_array(), -1)
                now = time.monotonic()

                display_output = np.zeros((self.s.display_h, self.s.display_w, 3), dtype=np.uint8)
                self.draw_target(display_output)

                shot = engine.get_shot_data(frame, now=now)

                shot_id = getattr(shot, "id", None) if shot is not None else None
                shot_ok = (shot is not None) and (shot_id is None or shot_id != self._last_consumed_shot_id)
                if shot_ok and shot_id is not None:
                    self._last_consumed_shot_id = shot_id

                if self.state == STATE_SELECT_MODE:
                    cv2.putText(display_output, "LASER TARGET", (50, 70),
                                cv2.FONT_HERSHEY_SIMPLEX, 1.8, (200, 200, 200), 4)

                    cv2.rectangle(display_output, (0, 0),
                                  (self.s.display_w // 2, self.s.display_h), (80, 80, 80), 3)
                    cv2.rectangle(display_output, (self.s.display_w // 2, 0),
                                  (self.s.display_w, self.s.display_h), (80, 80, 80), 3)

                    cv2.putText(display_output, "SHOT LEFT: 1 PLAYER", (80, self.s.display_h // 2),
                                cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 120), 3)
                    cv2.putText(display_output, "SHOT RIGHT: 2 PLAYERS", (self.s.display_w // 2 + 40, self.s.display_h // 2),
                                cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 120), 3)

                    cv2.putText(display_output, "Press [Q] or [ESC] to quit", (50, self.s.display_h - 40),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.9, (160, 160, 160), 2)

                    if shot_ok:
                        self.handle_select_mode(shot, now)

                elif self.state == STATE_BANNER:
                    self.draw_hit_table(display_output, 1)
                    self.draw_hit_table(display_output, 2)

                    cv2.putText(display_output, "NEXT SHOOTER", (50, 70),
                                cv2.FONT_HERSHEY_SIMPLEX, 1.4, (200, 200, 200), 3)

                    cv2.putText(display_output, self.banner_text,
                                (self.CENTER_X - 260, self.CENTER_Y),
                                cv2.FONT_HERSHEY_SIMPLEX, 2.2, (0, 255, 120), 5)

                    cv2.putText(display_output, "GET READY...", (50, 120),
                                cv2.FONT_HERSHEY_SIMPLEX, 1.0, (160, 160, 160), 3)

                    if now >= self.banner_until:
                        self.state = STATE_PLAY

                elif self.state == STATE_PLAY:
                    self.draw_hit_table(display_output, 1)
                    if self.play_mode == 2:
                        self.draw_hit_table(display_output, 2)

                    turn_text = "TURN: PLAYER 1" if self.play_mode == 1 else f"TURN: PLAYER {self.current_player}"
                    cv2.putText(display_output, turn_text,
                                (self.CENTER_X - 220, 50),
                                cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 255), 3)

                    if shot_ok:
                        dx = int(shot.nx * self.s.display_w)
                        dy = int(shot.ny * self.s.display_h)

                        margin = 10
                        if margin <= dx < self.s.display_w - margin and margin <= dy < self.s.display_h - margin:
                            self.apply_shot(dx, dy, now)

                elif self.state == STATE_RESULT:
                    self.draw_hit_table(display_output, 1)
                    if self.play_mode == 2:
                        self.draw_hit_table(display_output, 2)

                    if self.play_mode == 1:
                        text = f"SCORE: {self.total_score[1]}  ({self.hit_count[1]}/{MAX_HITS})"
                    else:
                        if self.total_score[1] > self.total_score[2]:
                            text = "PLAYER 1 WIN!"
                        elif self.total_score[2] > self.total_score[1]:
                            text = "PLAYER 2 WIN!"
                        else:
                            text = "DRAW!"

                    cv2.putText(display_output, text,
                                (self.CENTER_X - 320, 110),
                                cv2.FONT_HERSHEY_SIMPLEX, 2.0, (0, 255, 255), 4)

                    cv2.putText(display_output, "Hit to Reset", (self.CENTER_X - 150, 180),
                                cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3)

                    if shot_ok:
                        self.play_sound("reset")
                        self.reset_game()
                        self.state = STATE_SELECT_MODE

                display_output = cv2.addWeighted(display_output, 1.0, self.trail_canvas, 1.0, 0)
                cv2.imshow(self.win_name, display_output)

                k = cv2.waitKey(1) & 0xFF
                if k == ord("q") or k == 27:
                    break

        finally:
            cv2.destroyAllWindows()


Game = LaserTargetGame
