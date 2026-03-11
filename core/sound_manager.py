# core/sound_manager.py


import os
import pygame


class SoundManager:
    def __init__(self, sett=None):
        self.sett = sett
        self.enabled = bool(getattr(sett, "SOUND_ENABLED", True))

        self.freq = int(getattr(sett, "SOUND_FREQ", 44100))
        self.size = int(getattr(sett, "SOUND_SIZE", -16))
        self.channels = int(getattr(sett, "SOUND_CHANNELS", 1))
        self.buffer = int(getattr(sett, "SOUND_BUFFER", 256))

        self._initialized = False
        self._sounds: dict[str, "pygame.mixer.Sound | None"] = {}

    def init(self):
        if not self.enabled or self._initialized:
            return

        if not pygame.get_init():
            pygame.init()

        if not pygame.mixer.get_init():
            pygame.mixer.pre_init(self.freq, self.size, self.channels, self.buffer)
            pygame.mixer.init()

        self._initialized = True

    def load(self, key: str, filename: str, volume: float = 0.7):
        """
        存在すれば読み込み。無ければ None を登録。
        playしても落ちない。
        """
        if not self.enabled:
            self._sounds[key] = None
            return

        self.init()

        if not os.path.exists(filename):
            print(f"[WARN] sound file missing: {filename}")
            self._sounds[key] = None
            return

        try:
            snd = pygame.mixer.Sound(filename)
            snd.set_volume(float(volume))
            self._sounds[key] = snd
        except Exception as e:
            print(f"[WARN] failed to load sound '{key}': {filename} ({e})")
            self._sounds[key] = None

    def has(self, key: str) -> bool:
        return self._sounds.get(key) is not None

    def play(self, key: str, volume: float | None = None):
        if not self.enabled:
            return

        snd = self._sounds.get(key)
        if snd is None:
            return

        try:
            if volume is None:
                snd.play()
            else:
                old_volume = snd.get_volume()
                snd.set_volume(float(volume))
                snd.play()
                snd.set_volume(old_volume)
        except Exception as e:
            print(f"[WARN] failed to play sound '{key}' ({e})")

    def stop(self, key: str):
        snd = self._sounds.get(key)
        if snd is not None:
            try:
                snd.stop()
            except Exception:
                pass
