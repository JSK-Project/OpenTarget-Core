# games/exposure/game.py


import json
import time
from pathlib import Path

import cv2
import numpy as np
import pygame
from core.base_game import BaseGame


PROJECT_ROOT = Path(__file__).resolve().parents[2]  # OpenTarget-Core/
CONFIG_DIR = PROJECT_ROOT / "config"
SAVE_PATH = CONFIG_DIR / "exposure_override.json"


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _normalize_u8(img: np.ndarray) -> np.ndarray:
    """float/int16等を 0..255 uint8 に正規化（表示用）"""
    if img is None:
        return None
    if img.dtype == np.uint8:
        return img
    x = img.astype(np.float32)
    mn, mx = float(np.min(x)), float(np.max(x))
    if mx - mn < 1e-6:
        return np.zeros_like(x, dtype=np.uint8)
    y = (x - mn) * (255.0 / (mx - mn))
    return np.clip(y, 0, 255).astype(np.uint8)


def _gray_to_surface(gray_u8: np.ndarray) -> pygame.Surface:
    """2D uint8 -> pygame Surface (grayscale RGB)"""
    if gray_u8 is None:
        arr = np.zeros((1, 1, 3), dtype=np.uint8)
        return pygame.surfarray.make_surface(arr.swapaxes(0, 1))

    g = gray_u8
    if g.ndim != 2:
        g = cv2.cvtColor(g, cv2.COLOR_BGR2GRAY)
    rgb = np.stack([g, g, g], axis=2)
    return pygame.surfarray.make_surface(rgb.swapaxes(0, 1))


class ExposureGame(BaseGame):
    REQUIRES_CALIBRATION = False
    REQUIRES_LASER_ENGINE = False
    WINDOW_TITLE = "Exposure Tuning"

    def __init__(self, sett, sound):
        super().__init__(sett, sound)



        # ---- tunables (defaults) ----
        self.exposure_us = 12000
        self.gain = 1.0

        # 目視用しきい値（明るい点＝レーザー等が見えるか）
        self.thresh = 240
        self.show_mask = True

        # debug panel
        self.show_debug_panel = True

        # 保存値があれば読み込む
        self._load_override()

        # --- debug computation params (LaserEngine相当) ---
        self._rf_sigma = float(getattr(self.s, "laser_rf_sigma", 1.2))
        self._rf_patch_r = int(getattr(self.s, "laser_rf_patch_r", 25))
        self._rf_core_r = int(getattr(self.s, "laser_rf_core_r", 2))

        # 閾値（LaserEngineの判定用と同じ設定があるならそれを出す）
        self._rf_th_max = int(getattr(self.s, "laser_rf_th_max", 180))
        self._rf_th_core_patch = int(getattr(self.s, "laser_rf_th_core_patch", 25))

        # debug last
        self._dbg = {
            "rf_max": None,
            "core_mask": None,
            "patch_diff": None,
            "maxVal": None,
            "mean_core": None,
            "mean_patch": None,
            "diff": None,
            "peak_xy": None,
        }

    def _load_override(self):
        try:
            if SAVE_PATH.exists():
                data = json.loads(SAVE_PATH.read_text(encoding="utf-8"))
                self.exposure_us = int(data.get("ExposureTime", self.exposure_us))
                self.gain = float(data.get("AnalogueGain", self.gain))
                self.thresh = int(data.get("Threshold", self.thresh))
        except Exception as e:
            print("WARN: failed to load exposure_override.json:", e)

    def _save_override(self):
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        data = {
            "ExposureTime": int(self.exposure_us),
            "AnalogueGain": float(self.gain),
            "Threshold": int(self.thresh),
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "camera_profile": getattr(self.s, "CAMERA_PROFILE", "color"),
        }
        SAVE_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")
        print("Saved:", SAVE_PATH)

    def _apply_controls(self, picam2):
        try:
            picam2.set_controls(
                {
                    "ExposureTime": int(self.exposure_us),
                    "AnalogueGain": float(self.gain),
                    "AeEnable": False,
                }
            )
        except Exception:
            try:
                picam2.set_controls(
                    {
                        "ExposureTime": int(self.exposure_us),
                        "AnalogueGain": float(self.gain),
                    }
                )
            except Exception as e2:
                print("WARN: set_controls failed:", e2)

    def _frame_to_surface(self, frame_bgr: np.ndarray) -> pygame.Surface:
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        if rgb.shape[1] != self.s.display_w or rgb.shape[0] != self.s.display_h:
            rgb = cv2.resize(rgb, (self.s.display_w, self.s.display_h), interpolation=cv2.INTER_LINEAR)
        return pygame.surfarray.make_surface(rgb.swapaxes(0, 1))

    def _make_mask_overlay(self, frame_bgr: np.ndarray) -> pygame.Surface:
        gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
        _, binimg = cv2.threshold(gray, self.thresh, 255, cv2.THRESH_BINARY)
        binimg = cv2.medianBlur(binimg, 3)

        overlay = np.zeros((binimg.shape[0], binimg.shape[1], 3), dtype=np.uint8)
        overlay[:, :, 0] = binimg

        if overlay.shape[1] != self.s.display_w or overlay.shape[0] != self.s.display_h:
            overlay = cv2.resize(overlay, (self.s.display_w, self.s.display_h), interpolation=cv2.INTER_NEAREST)

        surf = pygame.surfarray.make_surface(overlay.swapaxes(0, 1))
        surf.set_alpha(140)
        return surf

    def _make_detect_img(self, frame_bgr: np.ndarray) -> np.ndarray:
        """
        exposure側は frame_bgr (OpenCV) が来る。
        - color      : R成分（BGRの2）
        - red_filter : gray
        - ir         : gray
        """
        profile = getattr(self.s, "CAMERA_PROFILE", "color")

        if frame_bgr.ndim == 2:
            return frame_bgr.astype(np.uint8, copy=False)

        if profile == "color":
            return frame_bgr[:, :, 2].astype(np.uint8, copy=False)

        return cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY).astype(np.uint8, copy=False)

    def _update_debug(self, frame_bgr: np.ndarray):
        det = self._make_detect_img(frame_bgr)

        rf_max = cv2.GaussianBlur(det, (0, 0), self._rf_sigma)

        _, maxVal, _, maxLoc = cv2.minMaxLoc(rf_max)
        cx, cy = maxLoc

        pr = self._rf_patch_r
        x0 = max(0, cx - pr)
        x1 = min(rf_max.shape[1], cx + pr + 1)
        y0 = max(0, cy - pr)
        y1 = min(rf_max.shape[0], cy + pr + 1)
        patch = rf_max[y0:y1, x0:x1]

        cr = self._rf_core_r
        x0c = max(0, cx - cr)
        x1c = min(rf_max.shape[1], cx + cr + 1)
        y0c = max(0, cy - cr)
        y1c = min(rf_max.shape[0], cy + cr + 1)
        core = rf_max[y0c:y1c, x0c:x1c]

        mean_patch = float(np.mean(patch)) if patch.size else 0.0
        mean_core = float(np.mean(core)) if core.size else 0.0
        diff = mean_core - mean_patch

        peak_th = max(0.0, float(maxVal) - 10.0)
        core_mask = (rf_max >= peak_th).astype(np.uint8) * 255
        patch_diff = rf_max.astype(np.float32) - mean_patch

        self._dbg["rf_max"] = _normalize_u8(rf_max)
        self._dbg["core_mask"] = core_mask.astype(np.uint8)
        self._dbg["patch_diff"] = _normalize_u8(patch_diff)
        self._dbg["maxVal"] = float(maxVal)
        self._dbg["mean_core"] = mean_core
        self._dbg["mean_patch"] = mean_patch
        self._dbg["diff"] = diff
        self._dbg["peak_xy"] = (int(cx), int(cy))

    def _draw_text(self, lines, x=30, y=30):
        yy = y
        for txt, is_big in lines:
            font = self.font if is_big else self.font_small
            img = font.render(txt, True, (220, 220, 220))
            self.screen.blit(img, (x, yy))
            yy += img.get_height() + 6

    def _blit_panel(self, img_u8_2d: np.ndarray, rect: pygame.Rect, title: str):
        surf = _gray_to_surface(img_u8_2d)
        surf = pygame.transform.smoothscale(surf, (rect.width, rect.height))
        self.screen.blit(surf, rect.topleft)

        pygame.draw.rect(self.screen, (180, 180, 180), rect, 2)

        t = self.font_small.render(title, True, (230, 230, 230))
        self.screen.blit(t, (rect.x + 8, rect.y + 6))

    def run(self, picam2, engine):
        running = True

        self._apply_controls(picam2)

        while running:
            self.clock.tick(60)

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    self._save_override()
                    running = False

                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        self._save_override()
                        running = False

                    elif event.key == pygame.K_UP:
                        self.exposure_us = _clamp(self.exposure_us + 500, 100, 200000)
                        self._apply_controls(picam2)
                    elif event.key == pygame.K_DOWN:
                        self.exposure_us = _clamp(self.exposure_us - 500, 100, 200000)
                        self._apply_controls(picam2)

                    elif event.key == pygame.K_RIGHT:
                        self.gain = _clamp(self.gain + 0.1, 1.0, 32.0)
                        self._apply_controls(picam2)
                    elif event.key == pygame.K_LEFT:
                        self.gain = _clamp(self.gain - 0.1, 1.0, 32.0)
                        self._apply_controls(picam2)

                    elif event.key == pygame.K_LEFTBRACKET:
                        self.thresh = _clamp(self.thresh - 1, 0, 255)
                    elif event.key == pygame.K_RIGHTBRACKET:
                        self.thresh = _clamp(self.thresh + 1, 0, 255)

                    elif event.key == pygame.K_m:
                        self.show_mask = not self.show_mask

                    elif event.key == pygame.K_d:
                        self.show_debug_panel = not self.show_debug_panel

                    elif event.key == pygame.K_s:
                        self._save_override()
                        if self.sound:
                            try:
                                self.sound.play("confirm")
                            except Exception:
                                pass

            frame = picam2.capture_array()
            frame = cv2.flip(frame, -1)

            self._update_debug(frame)

            self.screen.fill((0, 0, 0))

            cam_surf = self._frame_to_surface(frame)
            self.screen.blit(cam_surf, (0, 0))

            if self.show_mask:
                mask_surf = self._make_mask_overlay(frame)
                self.screen.blit(mask_surf, (0, 0))

            profile = getattr(self.s, "CAMERA_PROFILE", "color")

            dbg = self._dbg
            maxVal = dbg["maxVal"]
            mean_core = dbg["mean_core"]
            mean_patch = dbg["mean_patch"]
            diff = dbg["diff"]

            lines = [
                ("EXPOSURE TUNING MODE", True),
                (f"Profile:      {profile}   (CLI: --camera-profile color|red_filter|ir)", False),
                (f"ExposureTime: {self.exposure_us} us   (UP/DOWN)", False),
                (f"AnalogueGain: {self.gain:.1f}        (LEFT/RIGHT)", False),
                (f"Threshold:    {self.thresh}          ([ / ])   (mask only)", False),
                (f"Mask:         {'ON' if self.show_mask else 'OFF'}          (M)", False),
                (f"DebugPanel:   {'ON' if self.show_debug_panel else 'OFF'}          (D)", False),
                ("Save: S   Exit: ESC (auto-save)", False),
                (f"Save file: {SAVE_PATH}", False),
            ]

            if maxVal is not None:
                lines.append(
                    (f"RF max:{maxVal:.0f}  core:{mean_core:.0f}  patch:{mean_patch:.0f}  diff:{diff:.0f} "
                     f"(th_max:{self._rf_th_max} core_patch:{self._rf_th_core_patch})", False)
                )

            self._draw_text(lines, x=30, y=25)

            if self.show_debug_panel:
                pad = 16
                panel_w = int(self.s.display_w * 0.26)
                panel_h = int(self.s.display_h * 0.20)

                x = self.s.display_w - panel_w - pad
                y0 = pad + 10

                r1 = pygame.Rect(x, y0, panel_w, panel_h)
                r2 = pygame.Rect(x, y0 + panel_h + pad, panel_w, panel_h)
                r3 = pygame.Rect(x, y0 + (panel_h + pad) * 2, panel_w, panel_h)

                self._blit_panel(self._dbg["rf_max"], r1, "rf_max (blur peak)")
                self._blit_panel(self._dbg["core_mask"], r2, "core_mask (near-peak)")
                self._blit_panel(self._dbg["patch_diff"], r3, "patch_diff (peak - patch_mean)")

            pygame.display.flip()


Game = ExposureGame
