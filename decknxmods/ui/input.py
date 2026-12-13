"""Unified input: SDL GameController (Steam Input virtual pad), raw joysticks, keyboard.

Everything is turned into abstract actions; held directions auto-repeat.
"""
from __future__ import annotations

import pygame

UP, DOWN, LEFT, RIGHT = "up", "down", "left", "right"
A, B, X, Y = "a", "b", "x", "y"
LB, RB, START, SELECT = "lb", "rb", "start", "select"
PGUP, PGDN = "pgup", "pgdn"          # L2 / R2: scroll a page
DIRS = (UP, DOWN, LEFT, RIGHT)

REPEAT_DELAY = 0.38
REPEAT_RATE = 0.075
AXIS_ON = 0.55
AXIS_OFF = 0.35

try:  # pygame / pygame-ce
    from pygame._sdl2 import controller as sdl_controller  # type: ignore
except Exception:  # noqa: BLE001
    sdl_controller = None

_CTRL_EVENTS = {getattr(pygame, n, -1) for n in ("CONTROLLERBUTTONDOWN", "CONTROLLERBUTTONUP",
                                                  "CONTROLLERAXISMOTION")}

# Xbox-style layout as exposed by Steam Input on Linux (evdev order).
_JOY_BUTTONS = {0: A, 1: B, 2: X, 3: Y, 4: LB, 5: RB, 6: SELECT, 7: START}

_KEYS = {
    pygame.K_UP: UP, pygame.K_DOWN: DOWN, pygame.K_LEFT: LEFT, pygame.K_RIGHT: RIGHT,
    pygame.K_RETURN: A, pygame.K_KP_ENTER: A, pygame.K_SPACE: A,
    pygame.K_ESCAPE: B, pygame.K_BACKSPACE: B,
    pygame.K_F3: X, pygame.K_F4: Y, pygame.K_PAGEUP: LB, pygame.K_PAGEDOWN: RB,
    pygame.K_F10: START, pygame.K_MENU: START, pygame.K_F9: SELECT, pygame.K_TAB: RB,
}


def _ctrl_map() -> dict:
    m = {}
    for name, act in (("A", A), ("B", B), ("X", X), ("Y", Y), ("LEFTSHOULDER", LB),
                      ("RIGHTSHOULDER", RB), ("START", START), ("BACK", SELECT),
                      ("DPAD_UP", UP), ("DPAD_DOWN", DOWN), ("DPAD_LEFT", LEFT), ("DPAD_RIGHT", RIGHT)):
        v = getattr(pygame, "CONTROLLER_BUTTON_" + name, None)
        if v is not None:
            m[v] = act
    return m


class InputMapper:
    def __init__(self):
        self.controllers: dict[int, object] = {}   # instance_id -> Controller
        self.joysticks: dict[int, object] = {}     # instance_id -> Joystick
        self.ctrl_buttons = _ctrl_map()
        self.held: dict[str, str] = {}             # source -> direction
        self.timer: dict[str, float] = {}
        self.axis_state: dict[tuple, str | None] = {}
        self.last_device = "pad"
        self.text_mode = False                     # keyboard typing goes to text, not actions
        self.stick: dict[tuple, float] = {}        # right stick vertical deflection per device
        self._rescan_in = 2.0
        if sdl_controller is not None:
            try:
                sdl_controller.init()
            except Exception:  # noqa: BLE001
                pass
        self.scan()

    # -------------------------------------------------------------- devices
    def scan(self) -> None:
        """(Re)open every connected pad: built-in handheld pad plus any USB/Bluetooth pads."""
        try:
            count = pygame.joystick.get_count()
        except pygame.error:
            return
        for i in range(count):
            try:
                if sdl_controller is not None and sdl_controller.is_controller(i):
                    c = sdl_controller.Controller(i)
                    iid = c.as_joystick().get_instance_id()
                    if iid not in self.controllers:
                        self.controllers[iid] = c
                        self.joysticks.pop(iid, None)
                    continue
                j = pygame.joystick.Joystick(i)
                iid = j.get_instance_id()
                if iid not in self.controllers and iid not in self.joysticks:
                    j.init()
                    self.joysticks[iid] = j
            except Exception:  # noqa: BLE001 - device vanished mid-scan
                continue
        # forget pads that are gone
        try:
            alive = {pygame.joystick.Joystick(i).get_instance_id() for i in range(count)}
        except pygame.error:
            alive = set()
        for iid in list(self.controllers):
            if iid not in alive:
                self.controllers.pop(iid, None)
        for iid in list(self.joysticks):
            if iid not in alive:
                self.joysticks.pop(iid, None)

    @property
    def pad_count(self) -> int:
        return len(self.controllers) + len(self.joysticks)

    @property
    def has_pad(self) -> bool:
        return bool(self.controllers or self.joysticks)

    # ---------------------------------------------------------------- events
    def _press_dir(self, source: str, d: str | None, out: list) -> None:
        prev = self.held.get(source)
        if d == prev:
            return
        if d is None:
            self.held.pop(source, None)
            self.timer.pop(source, None)
            return
        self.held[source] = d
        self.timer[source] = REPEAT_DELAY
        out.append(d)

    def handle(self, ev) -> list[str]:
        out: list[str] = []
        t = ev.type
        if t in (pygame.JOYDEVICEADDED, getattr(pygame, "CONTROLLERDEVICEADDED", -2)):
            self.scan()
        elif t in (pygame.JOYDEVICEREMOVED, getattr(pygame, "CONTROLLERDEVICEREMOVED", -2)):
            iid = getattr(ev, "instance_id", None)
            self.controllers.pop(iid, None)
            self.joysticks.pop(iid, None)
            for src in [k for k in self.held if str(iid) in k.split(":")[:2]]:
                self.held.pop(src, None)
                self.timer.pop(src, None)
        elif t in _CTRL_EVENTS:
            self.last_device = "pad"
            if t == pygame.CONTROLLERBUTTONDOWN:
                act = self.ctrl_buttons.get(ev.button)
                if act in DIRS:
                    self._press_dir(f"dpad:{ev.instance_id}", act, out)
                elif act:
                    out.append(act)
            elif t == pygame.CONTROLLERBUTTONUP:
                act = self.ctrl_buttons.get(ev.button)
                if act in DIRS and self.held.get(f"dpad:{ev.instance_id}") == act:
                    self._press_dir(f"dpad:{ev.instance_id}", None, out)
            elif ev.axis == getattr(pygame, "CONTROLLER_AXIS_RIGHTY", 3):
                self.stick[("c", ev.instance_id)] = ev.value / 32767.0
            elif ev.axis != getattr(pygame, "CONTROLLER_AXIS_RIGHTX", 2):
                self._axis(("c", ev.instance_id, ev.axis), ev.value / 32767.0, out,
                           horizontal=ev.axis in (getattr(pygame, "CONTROLLER_AXIS_LEFTX", 0),),
                           vertical=ev.axis in (getattr(pygame, "CONTROLLER_AXIS_LEFTY", 1),),
                           trigger=ev.axis in (getattr(pygame, "CONTROLLER_AXIS_TRIGGERLEFT", 4),
                                               getattr(pygame, "CONTROLLER_AXIS_TRIGGERRIGHT", 5)),
                           axis=ev.axis)
        elif t == pygame.JOYBUTTONDOWN and ev.instance_id not in self.controllers:
            self.last_device = "pad"
            act = _JOY_BUTTONS.get(ev.button)
            if act:
                out.append(act)
        elif t == pygame.JOYHATMOTION and ev.instance_id not in self.controllers:
            self.last_device = "pad"
            x, y = ev.value
            d = LEFT if x < 0 else RIGHT if x > 0 else UP if y > 0 else DOWN if y < 0 else None
            self._press_dir(f"hat:{ev.instance_id}", d, out)
        elif t == pygame.JOYAXISMOTION and ev.instance_id not in self.controllers:
            if ev.axis in (0, 1):
                self._axis(("j", ev.instance_id, ev.axis), ev.value, out,
                           horizontal=ev.axis == 0, vertical=ev.axis == 1)
            else:                                   # right stick: axes 2/3, or 3/4 on pads with 6 axes (LT on 2)
                j = self.joysticks.get(ev.instance_id)
                ry = 4 if j is not None and j.get_numaxes() >= 6 else 3
                if ev.axis == ry:
                    self.stick[("j", ev.instance_id)] = ev.value
        elif t == pygame.KEYDOWN:
            self.last_device = "keyboard"
            if self.text_mode and ev.key not in (pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT,
                                                  pygame.K_RIGHT, pygame.K_RETURN, pygame.K_ESCAPE,
                                                  pygame.K_KP_ENTER, pygame.K_TAB):
                return out
            act = _KEYS.get(ev.key)
            if act in DIRS:
                self._press_dir(f"key{ev.key}", act, out)
            elif act:
                out.append(act)
        elif t == pygame.KEYUP:
            src = f"key{ev.key}"
            if src in self.held:
                self._press_dir(src, None, out)
        return out

    def _axis(self, key, value: float, out: list, horizontal=False, vertical=False,
              trigger=False, axis=None) -> None:
        if trigger:  # LT/RT act as page up/down shoulder buttons
            prev = self.axis_state.get(key)
            on = value > 0.6
            if on and not prev:
                out.append(PGUP if axis == getattr(pygame, "CONTROLLER_AXIS_TRIGGERLEFT", 4) else PGDN)
            self.axis_state[key] = "on" if on else None
            return
        if not (horizontal or vertical):
            return
        prev = self.axis_state.get(key)
        d = None
        if abs(value) > AXIS_ON or (prev and abs(value) > AXIS_OFF):
            d = (RIGHT if value > 0 else LEFT) if horizontal else (DOWN if value > 0 else UP)
        if d != prev:
            self.axis_state[key] = d
            self.last_device = "pad"
            self._press_dir(f"axis:{key[1]}:{key}", d, out)

    def update(self, dt: float) -> list[str]:
        out = []
        self._rescan_in -= dt
        if self._rescan_in <= 0:          # catches pads whose hot-plug event we missed
            self._rescan_in = 3.0
            self.scan()
        for src, d in list(self.held.items()):
            self.timer[src] = self.timer.get(src, REPEAT_DELAY) - dt
            if self.timer[src] <= 0:
                self.timer[src] += REPEAT_RATE
                out.append(d)
        return out

    def stick_y(self) -> float:
        """Right-stick vertical deflection, -1..1 with a dead zone (positive = down)."""
        best = 0.0
        for v in self.stick.values():
            if abs(v) > 0.2 and abs(v) > abs(best):
                best = v
        return best

    def reset(self) -> None:
        self.held.clear()
        self.timer.clear()
