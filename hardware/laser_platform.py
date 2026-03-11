# hardware/laser_platform.py


import cv2
import numpy as np
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple, List


@dataclass(frozen=True)
class ShotData:
    id: int
    t: float                 # time.monotonic()
    nx: float                # 0..1
    ny: float                # 0..1
    x: int                   # display px
    y: int                   # display px
    source: str = "laser"

    strength: Optional[float] = None
    confidence: Optional[float] = None

    frame_index: Optional[int] = None
    camera_ts: Optional[int] = None
    meta: Dict[str, Any] = field(default_factory=dict)

    @property
    def timestamp(self) -> float:
        # 旧互換（monotonicを返す）
        return self.t

    def to_dict(self):
        return {
            "pos": (self.nx, self.ny),
            "timestamp": self.t,
            "confidence": self.confidence if self.confidence is not None else 1.0,
            "id": self.id,
            "source": self.source,
            "x": self.x,
            "y": self.y,
            "strength": self.strength,
            "frame_index": self.frame_index,
            "camera_ts": self.camera_ts,
            "meta": self.meta,
        }


def _normalize_u8(img: Optional[np.ndarray]) -> Optional[np.ndarray]:
    """表示用：dtypeがuint8以外でも0..255に正規化してuint8化"""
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


class LaserEngine:
    """
    - time.monotonic() 統一
    - 連続フレーム/残光を 1ショットにまとめる（クラスター）
    - ShotData に単調増加ID付与
    - 3プロファイル対応:
        * color      : HSVで赤検出（既存方式）
        * red_filter : 明るさ検出（赤フィルタでほぼモノクロ）
        * ir         : 明るさ検出（IRカメラ+IRフィルタ）
    - Debug:
        * 旧来：cv2.imshowウィンドウ復活（DEBUG_LASER=True）
        * export：last_debug["rf_max","core_mask","patch_diff","detect_img","profile"]
    """

    def __init__(self, settings, matrix, sync=None):
        self.s = settings
        self.matrix = matrix
        self.sync = sync

        # ---- debug flag ----
        self._debug = bool(getattr(self.s, "DEBUG_LASER", False))

        # ---- profile ----
        self._profile_default = getattr(self.s, "CAMERA_PROFILE", "color")  # color / red_filter / ir

        # ---- frame color order ----
        # 旧コードは RGB2HSV を使っていた（Picamera2 RGB888想定）。
        # もしBGRで来る環境なら Settings 側で True にする。
        self._frame_is_bgr = bool(getattr(self.s, "FRAME_IS_BGR", False))

        # ---- kernel ----
        self._kernel = np.ones((3, 3), np.uint8)

        # ===== HSV用 =====
        self._hsv_s_min = int(getattr(self.s, "laser_hsv_s_min", 120))
        self._hsv_v_min = int(getattr(self.s, "laser_hsv_v_min", 180))

        # ===== brightness用 =====
        self._rf_th_max = int(getattr(self.s, "laser_rf_th_max", 180))
        self._rf_th_core_patch = int(getattr(self.s, "laser_rf_th_core_patch", 25))
        self._rf_sigma = float(getattr(self.s, "laser_rf_sigma", 1.2))
        self._rf_patch_r = int(getattr(self.s, "laser_rf_patch_r", 25))
        self._rf_core_r = int(getattr(self.s, "laser_rf_core_r", 2))

        # ===== ROI =====
        self._roi_inset_px = int(getattr(self.s, "laser_roi_inset_px", 18))
        self._roi_erode_iter = int(getattr(self.s, "laser_roi_erode_iter", 1))
        self._roi_erode_ksize = int(getattr(self.s, "laser_roi_erode_ksize", 7))

        self._roi_mask = None
        self._roi_poly = None

        self._H_inv = None
        if self.matrix is not None:
            try:
                self._H_inv = np.linalg.inv(self.matrix)
            except Exception:
                self._H_inv = None

        # ===== cluster =====
        self._shot_id = 0
        self._queue: List[ShotData] = []

        self._cluster_active = False
        self._t_last = 0.0

        self._best_score = -1.0
        self._best_t = 0.0
        self._best_dxdy: Optional[Tuple[float, float]] = None
        self._best_meta: Dict[str, Any] = {}

        self._cluster_gap_sec = float(getattr(self.s, "laser_cluster_gap_sec", 0.08))
        self._cluster_max_jump_px = float(getattr(self.s, "laser_cluster_max_jump_px", 140.0))
        self._min_intershot_sec = float(getattr(self.s, "laser_min_intershot_sec", 0.02))
        self._last_emit_t = -1e9

        # ===== sync gate (future) =====
        self._sync_gate_pre = float(getattr(self.s, "laser_sync_gate_pre_sec", 0.02))
        self._sync_gate_post = float(getattr(self.s, "laser_sync_gate_post_sec", 0.06))
        self._pending_pulse: Optional[Tuple[float, Any]] = None

        # ===== debug export =====
        self.last_debug: Dict[str, Any] = {
            "rf_max": None,       # 2D uint8
            "core_mask": None,    # 2D uint8
            "patch_diff": None,   # 2D float/int
            "detect_img": None,   # 2D uint8
            "profile": getattr(self.s, "CAMERA_PROFILE", "color"),
        }

    # -------------------------
    # Detect image per profile
    # -------------------------
    def _make_detect_img(self, frame: np.ndarray) -> np.ndarray:
        """
        戻り値: 検出用 2D uint8
        color: R成分（RGB想定なら[:,:,0] / BGRなら[:,:,2]）
        red_filter/ir: 明るさ（GRAY）
        """
        profile = getattr(self.s, "CAMERA_PROFILE", "color")

        if frame.ndim == 2:
            return frame.astype(np.uint8, copy=False)

        if profile == "color":
            if self._frame_is_bgr:
                return frame[:, :, 2].astype(np.uint8, copy=False)  # BGRのR
            return frame[:, :, 0].astype(np.uint8, copy=False)      # RGBのR

        # red_filter / ir は明るさでOK
        if self._frame_is_bgr:
            det = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        else:
            det = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
        return det.astype(np.uint8, copy=False)

    # -------------------------
    # Public API
    # -------------------------
    def get_shot_data(
        self,
        frame,
        now: Optional[float] = None,
        frame_index: Optional[int] = None,
        camera_ts: Optional[int] = None
    ):
        if self.matrix is None:
            return None
        if now is None:
            now = time.monotonic()

        if self._queue:
            return self._queue.pop(0)

        self._ensure_roi_mask(frame)
        self._poll_sync(now)

        if not self._sync_gate_allows(now):
            self._maybe_finalize_cluster(now, frame_index, camera_ts)
            if self._queue:
                return self._queue.pop(0)
            return None

        profile = getattr(self.s, "CAMERA_PROFILE", self._profile_default)
        self.last_debug["profile"] = profile

        detect_img = self._make_detect_img(frame)
        self.last_debug["detect_img"] = detect_img

        if profile == "color":
            cand = self._detect_color_hsv_candidate(frame, detect_img)
        elif profile in ("red_filter", "ir"):
            cand = self._detect_brightness_candidate(detect_img, profile=profile)
        else:
            cand = self._detect_brightness_candidate(detect_img, profile=str(profile))

        if cand is not None:
            dx, dy, score, strength, meta = cand
            self._update_cluster(now, dx, dy, score, strength, meta)
        else:
            self._maybe_finalize_cluster(now, frame_index, camera_ts)

        if self._queue:
            return self._queue.pop(0)
        return None

    # -------------------------
    # Sync (future-ready)
    # -------------------------
    def _poll_sync(self, now: float):
        if self.sync is None:
            return
        poll = getattr(self.sync, "poll_pulse", None)
        if poll is None:
            return
        try:
            res = poll()
        except Exception:
            return
        if res is None:
            return
        if isinstance(res, tuple) and len(res) >= 1:
            pulse_t = float(res[0])
            trig_id = res[1] if len(res) >= 2 else None
            self._pending_pulse = (pulse_t, trig_id)

    def _sync_gate_allows(self, now: float) -> bool:
        if self._pending_pulse is None:
            return True
        pulse_t, _ = self._pending_pulse
        return (pulse_t - self._sync_gate_pre) <= now <= (pulse_t + self._sync_gate_post)

    # -------------------------
    # Cluster logic
    # -------------------------
    def _update_cluster(self, now: float, dx: float, dy: float,
                        score: float, strength: Optional[float], meta: Dict[str, Any]):
        if not self._cluster_active:
            self._cluster_active = True
            self._t_last = now
            self._best_score = score
            self._best_t = now
            self._best_dxdy = (dx, dy)
            self._best_meta = dict(meta)
            if strength is not None:
                self._best_meta["strength"] = strength
            return

        dt = now - self._t_last
        if dt > self._cluster_gap_sec:
            self._finalize_cluster(self._best_t)
            self._cluster_active = True
            self._t_last = now
            self._best_score = score
            self._best_t = now
            self._best_dxdy = (dx, dy)
            self._best_meta = dict(meta)
            if strength is not None:
                self._best_meta["strength"] = strength
            return

        self._t_last = now

        # 大ジャンプでも基本はマージ（必要なら分割方針に変えられる）
        if self._best_dxdy is not None:
            bx, by = self._best_dxdy
            dist = ((dx - bx) ** 2 + (dy - by) ** 2) ** 0.5
            if dist > self._cluster_max_jump_px:
                meta = dict(meta)
                meta["note"] = "large_jump_merged"

        if score > self._best_score:
            self._best_score = score
            self._best_t = now
            self._best_dxdy = (dx, dy)
            self._best_meta = dict(meta)
            if strength is not None:
                self._best_meta["strength"] = strength

    def _maybe_finalize_cluster(self, now: float,
                               frame_index: Optional[int], camera_ts: Optional[int]):
        if not self._cluster_active:
            return
        if (now - self._t_last) <= self._cluster_gap_sec:
            return
        self._finalize_cluster(self._best_t, frame_index=frame_index, camera_ts=camera_ts)

    def _finalize_cluster(self, event_t: float,
                          frame_index: Optional[int] = None, camera_ts: Optional[int] = None):
        if (event_t - self._last_emit_t) < self._min_intershot_sec:
            self._cluster_reset()
            return
        if self._best_dxdy is None:
            self._cluster_reset()
            return

        dx, dy = self._best_dxdy
        nx = float(dx) / float(self.s.display_w)
        ny = float(dy) / float(self.s.display_h)

        self._shot_id += 1

        meta = dict(self._best_meta)
        if self._pending_pulse is not None:
            pulse_t, trig_id = self._pending_pulse
            meta["pulse_t"] = pulse_t
            meta["trigger_id"] = trig_id

        shot = ShotData(
            id=self._shot_id,
            t=event_t,
            nx=nx, ny=ny,
            x=int(dx), y=int(dy),
            source="laser",
            strength=meta.get("strength", None),
            confidence=float(self._best_score),
            frame_index=frame_index,
            camera_ts=camera_ts,
            meta=meta
        )
        self._queue.append(shot)
        self._last_emit_t = event_t
        self._pending_pulse = None
        self._cluster_reset()

    def _cluster_reset(self):
        self._cluster_active = False
        self._t_last = 0.0
        self._best_score = -1.0
        self._best_t = 0.0
        self._best_dxdy = None
        self._best_meta = {}

    # -------------------------
    # ROI mask
    # -------------------------
    def _ensure_roi_mask(self, frame):
        if self._roi_mask is not None:
            return
        if self._H_inv is None:
            return

        h, w = frame.shape[:2]
        inset = max(0, self._roi_inset_px)

        disp_corners = np.array([[
            [float(0 + inset), float(0 + inset)],
            [float(self.s.display_w - 1 - inset), float(0 + inset)],
            [float(self.s.display_w - 1 - inset), float(self.s.display_h - 1 - inset)],
            [float(0 + inset), float(self.s.display_h - 1 - inset)],
        ]], dtype=np.float32)

        cam_corners = cv2.perspectiveTransform(disp_corners, self._H_inv)[0]
        cam_corners[:, 0] = np.clip(cam_corners[:, 0], 0, w - 1)
        cam_corners[:, 1] = np.clip(cam_corners[:, 1], 0, h - 1)

        poly = np.round(cam_corners).astype(np.int32)
        self._roi_poly = poly

        mask = np.zeros((h, w), dtype=np.uint8)
        cv2.fillConvexPoly(mask, poly, 255)

        it = max(0, self._roi_erode_iter)
        if it > 0:
            k = max(3, self._roi_erode_ksize)
            if k % 2 == 0:
                k += 1
            ker = np.ones((k, k), np.uint8)
            mask = cv2.erode(mask, ker, iterations=it)

        self._roi_mask = mask

    # -------------------------
    # Candidate detection
    # cand: (dx, dy, score, strength, meta)
    # -------------------------
    def _detect_color_hsv_candidate(self, frame, detect_img: np.ndarray):
        # frameがBGRならHSV変換をBGRに合わせる
        if self._frame_is_bgr:
            hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        else:
            hsv = cv2.cvtColor(frame, cv2.COLOR_RGB2HSV)

        smin = self._hsv_s_min
        vmin = self._hsv_v_min

        mask1 = cv2.inRange(hsv, (0,   smin, vmin), (10,  255, 255))
        mask2 = cv2.inRange(hsv, (160, smin, vmin), (180, 255, 255))
        mask = cv2.add(mask1, mask2)
        mask = cv2.dilate(mask, self._kernel, iterations=1)

        if self._roi_mask is not None:
            mask = cv2.bitwise_and(mask, self._roi_mask)

        # export debug frames
        rf_max = cv2.GaussianBlur(detect_img, (0, 0), self._rf_sigma)
        self.last_debug["rf_max"] = _normalize_u8(rf_max)
        self.last_debug["core_mask"] = mask.copy()
        patch_diff = rf_max.astype(np.float32) - cv2.GaussianBlur(rf_max, (0, 0), self._rf_sigma * 2.0).astype(np.float32)
        self.last_debug["patch_diff"] = patch_diff

        debug_frame = frame.copy()
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            self._show_debug(mask, debug_frame, "HSV: no contours")
            return None

        best = None  # (score, cx, cy, area, circularity)
        for c in contours:
            area = cv2.contourArea(c)
            if not (self.s.laser_size_min < area < self.s.laser_size_max):
                continue
            per = cv2.arcLength(c, True)
            circularity = 4 * np.pi * area / (per * per + 1e-6)
            score = circularity * 10.0 + area * 0.001
            if (best is None) or (score > best[0]):
                M = cv2.moments(c)
                if M["m00"] == 0:
                    continue
                cx = int(M["m10"] / M["m00"])
                cy = int(M["m01"] / M["m00"])
                best = (score, cx, cy, float(area), float(circularity))

        if best is None:
            self._show_debug(mask, debug_frame, "HSV: filtered out")
            return None

        score, cx, cy, area, circ = best
        dx, dy = self._cam_to_display(cx, cy)
        if dx is None:
            self._show_debug(mask, debug_frame, "HSV: outside display")
            return None

        cv2.circle(debug_frame, (cx, cy), 6, (0, 0, 255), 2)
        self._show_debug(mask, debug_frame, f"HSV area:{area:.1f} circ:{circ:.2f}")

        meta = {"profile": "color", "area": area, "circularity": circ, "cam_xy": (cx, cy)}
        strength = area
        return (dx, dy, float(score), float(strength), meta)

    def _detect_brightness_candidate(self, detect_img: np.ndarray, profile: str):
        img = detect_img

        if self._roi_mask is not None:
            img = cv2.bitwise_and(img, img, mask=self._roi_mask)

        rf_max = cv2.GaussianBlur(img, (0, 0), self._rf_sigma)

        _, maxVal, _, maxLoc = cv2.minMaxLoc(rf_max)
        cx, cy = maxLoc

        pr = self._rf_patch_r
        x0 = max(0, cx - pr); x1 = min(rf_max.shape[1], cx + pr + 1)
        y0 = max(0, cy - pr); y1 = min(rf_max.shape[0], cy + pr + 1)
        patch = rf_max[y0:y1, x0:x1]

        cr = self._rf_core_r
        x0c = max(0, cx - cr); x1c = min(rf_max.shape[1], cx + cr + 1)
        y0c = max(0, cy - cr); y1c = min(rf_max.shape[0], cy + cr + 1)
        core = rf_max[y0c:y1c, x0c:x1c]

        mean_patch = float(np.mean(patch)) if patch.size else 0.0
        mean_core = float(np.mean(core)) if core.size else 0.0
        diff = mean_core - mean_patch

        # export debug frames
        peak_th = max(0.0, float(maxVal) - 10.0)
        core_mask = (rf_max >= peak_th).astype(np.uint8) * 255
        if self._roi_mask is not None:
            core_mask = cv2.bitwise_and(core_mask, self._roi_mask)

        patch_diff = rf_max.astype(np.float32) - mean_patch

        self.last_debug["rf_max"] = _normalize_u8(rf_max)
        self.last_debug["core_mask"] = core_mask
        self.last_debug["patch_diff"] = patch_diff

        # 判定
        if maxVal < self._rf_th_max:
            self._show_debug_peak(rf_max, cx, cy, maxVal, mean_core, mean_patch, f"{profile}: max<th")
            return None
        if diff < self._rf_th_core_patch:
            self._show_debug_peak(rf_max, cx, cy, maxVal, mean_core, mean_patch, f"{profile}: core-patch<th")
            return None

        dx, dy = self._cam_to_display(cx, cy)
        if dx is None:
            self._show_debug_peak(rf_max, cx, cy, maxVal, mean_core, mean_patch, f"{profile}: outside")
            return None

        score = float(maxVal + diff)
        strength = float(maxVal)
        meta = {
            "profile": str(profile),
            "maxVal": float(maxVal),
            "mean_core": mean_core,
            "mean_patch": mean_patch,
            "diff": float(diff),
            "cam_xy": (int(cx), int(cy)),
        }

        self._show_debug_peak(rf_max, cx, cy, maxVal, mean_core, mean_patch, f"{profile}: CAND")
        return (dx, dy, score, strength, meta)

    # -------------------------
    # Transform cam -> display
    # -------------------------
    def _cam_to_display(self, cx, cy):
        pts = np.array([[[float(cx), float(cy)]]], dtype=np.float32)
        disp_pt = cv2.perspectiveTransform(pts, self.matrix)
        dx, dy = disp_pt[0][0]
        if not (0 <= dx < self.s.display_w and 0 <= dy < self.s.display_h):
            return None, None
        return float(dx), float(dy)

    # -------------------------
    # Debug (OpenCV windows)  ←★復活
    # -------------------------
    def _show_debug(self, mask, debug_frame, extra_text=""):
        if not self._debug:
            return
        if self._roi_poly is not None:
            cv2.polylines(debug_frame, [self._roi_poly], True, (255, 0, 0), 2)
        if extra_text:
            cv2.putText(debug_frame, extra_text, (10, 25),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)

        cv2.imshow("Laser Mask", mask)
        cv2.imshow("Laser Debug", debug_frame)
        cv2.waitKey(1)

    def _show_debug_peak(self, rf_max, cx, cy, maxVal, mean_core, mean_patch, tag):
        if not self._debug:
            return
        vis = cv2.normalize(rf_max, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
        vis = cv2.cvtColor(vis, cv2.COLOR_GRAY2BGR)

        if self._roi_poly is not None:
            cv2.polylines(vis, [self._roi_poly], True, (255, 0, 0), 2)

        cv2.circle(vis, (int(cx), int(cy)), 6, (255, 255, 255), 2)

        diff = mean_core - mean_patch
        txt = f"{tag} max:{maxVal:.0f} core:{mean_core:.0f} patch:{mean_patch:.0f} diff:{diff:.0f}"
        cv2.putText(vis, txt, (10, 25),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

        cv2.imshow("Laser Debug (Peak)", vis)
        cv2.waitKey(1)
