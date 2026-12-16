"""Heater model definitions.

Everything model-specific lives here, so supporting another Philips Air+
heater means adding one ``HeaterModel`` entry; the entities are generic.

Property ids are the "new generation" Philips data points (``D03xxx``). The
cloud relays the same properties the device exposes locally over CoAP, so
kongo09/philips-airpurifier-coap is a good source for the mapping of other
models. Use the integration's diagnostics download to see the raw properties
your device reports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PRESET_AUTO = "auto"
PRESET_HIGH = "high"
PRESET_LOW = "low"
PRESET_MEDIUM = "medium"
PRESET_VENTILATION = "ventilation"

# Heating levels reported by the device (normalized names)
LEVEL_OFF = "off"
LEVEL_IDLE = "idle"
LEVEL_FAN = "fan"
LEVEL_LOW = "low"
LEVEL_MEDIUM = "medium"
LEVEL_STRONG = "strong"
HEATING_LEVELS = [LEVEL_OFF, LEVEL_IDLE, LEVEL_FAN, LEVEL_LOW, LEVEL_MEDIUM, LEVEL_STRONG]


def same_value(reported: Any, expected: Any) -> bool:
    """Compare a reported value with an expected one.

    Values may arrive as numbers or numeric strings depending on the cloud, so
    ``"3"`` matches ``3``.
    """
    if reported == expected:
        return True
    try:
        return int(reported) == int(expected)
    except (TypeError, ValueError):
        return False


@dataclass(frozen=True, kw_only=True)
class ToggleProperty:
    """A device property that maps to an on/off switch."""

    key: str  # translation key / unique id suffix
    prop: str
    on: int
    off: int


@dataclass(frozen=True, kw_only=True)
class HeaterModel:
    """Describes how one heater model exposes its features."""

    name: str
    # Model numbers (``ctn``) this definition applies to, matched by prefix
    ctn_prefixes: tuple[str, ...]

    power: str
    power_on: int = 1
    power_off: int = 0

    target_temp: str
    min_temp: int
    max_temp: int

    temperature: str
    temperature_divisor: float = 1

    # preset name -> properties to write (power on is added automatically)
    presets: dict[str, dict[str, int]]
    # how to recognise a preset in reported data, when that differs from what
    # is written (default: the preset's own properties)
    preset_detect: dict[str, tuple[dict[str, int], ...]] = field(default_factory=dict)
    # presets that heat; the Heating switch is "on" in any of these
    heating_presets: tuple[str, ...]
    default_heating_preset: str
    # presets shown as HVAC mode "auto" / "fan only" in the climate entity
    auto_preset: str | None = None
    fan_preset: str | None = None

    heating_level: str | None = None
    heating_level_values: dict[int, str] = field(default_factory=dict)

    oscillation: str | None = None
    oscillation_on: int = 0
    oscillation_off: int = 0

    error_code: str | None = None
    toggles: tuple[ToggleProperty, ...] = ()

    def is_on(self, data: dict) -> bool:
        """True if the device reports power on."""
        return same_value(data.get(self.power), self.power_on)

    def preset_for(self, data: dict) -> str | None:
        """Return the preset that matches the reported properties."""
        for name, pattern in self.presets.items():
            for candidate in self.preset_detect.get(name, (pattern,)):
                if all(same_value(data.get(k), v) for k, v in candidate.items()):
                    return name
        return None

    def room_temperature(self, data: dict) -> float | None:
        """Room temperature in °C."""
        raw = data.get(self.temperature)
        if raw is None or isinstance(raw, bool):
            return None
        try:
            return round(float(raw) / self.temperature_divisor, 1)
        except (TypeError, ValueError):
            return None

    def level_for(self, data: dict) -> str | None:
        """Normalized heating level."""
        if not self.is_on(data):
            return LEVEL_OFF
        if self.heating_level is None:
            return None
        value = data.get(self.heating_level)
        for raw, level in self.heating_level_values.items():
            if same_value(value, raw):
                return level
        return None


CX5120 = HeaterModel(
    name="CX5120",
    ctn_prefixes=("CX5120",),
    power="D03102",
    target_temp="D0310E",
    min_temp=1,
    max_temp=37,
    temperature="D03224",
    temperature_divisor=10,
    presets={
        PRESET_AUTO: {"D0310A": 3, "D0310C": 0},
        PRESET_HIGH: {"D0310A": 3, "D0310C": 65},
        PRESET_LOW: {"D0310A": 3, "D0310C": 66},
        PRESET_VENTILATION: {"D0310A": 1, "D0310C": -127},
    },
    # Fan only is written as D0310C=-127 (as the local protocol does); the
    # app's code suggests 127, so recognise any D0310A=1 as fan only.
    preset_detect={PRESET_VENTILATION: ({"D0310A": 1},)},
    heating_presets=(PRESET_AUTO, PRESET_HIGH, PRESET_LOW),
    default_heating_preset=PRESET_AUTO,
    auto_preset=PRESET_AUTO,
    fan_preset=PRESET_VENTILATION,
    heating_level="D0313F",
    heating_level_values={
        65: LEVEL_STRONG,
        67: LEVEL_MEDIUM,
        68: LEVEL_LOW,
        -16: LEVEL_IDLE,
        0: LEVEL_FAN,
    },
    oscillation="D0320F",
    oscillation_on=17222,
    oscillation_off=0,
    error_code="D03240",
    toggles=(
        ToggleProperty(key="child_lock", prop="D03103", on=1, off=0),
        ToggleProperty(key="beep", prop="D03130", on=100, off=0),
    ),
)

MODELS: tuple[HeaterModel, ...] = (CX5120,)
DEFAULT_MODEL = CX5120


def model_for(ctn: str | None) -> HeaterModel | None:
    """Find the definition for a model number such as ``CX5120/11``."""
    if not ctn:
        return None
    ctn = ctn.upper()
    for model in MODELS:
        if any(ctn.startswith(prefix) for prefix in model.ctn_prefixes):
            return model
    return None
