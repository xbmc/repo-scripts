from dataclasses import dataclass, fields
from enum import Enum
from typing import Union


class HomeAssistantSunState(Enum):
    ABOVE_HORIZON = "above_horizon"
    BELOW_HORIZON = "below_horizon"

    @classmethod
    def parse(cls, value) -> Union["HomeAssistantSunState", None]:
        try:
            return cls(value)
        except ValueError:
            return None     # 'unavailable', 'unknown', ...


@dataclass
class HomeAssistantSunInfo:
    state: HomeAssistantSunState
    next_dawn: str
    next_dusk: str
    next_midnight: str
    next_noon: str
    next_rising: str
    next_setting: str
    elevation: float
    azimuth: float
    rising: bool
    friendly_name: str

    @classmethod
    def from_state(cls, state, attributes) -> "HomeAssistantSunInfo":
        """Takes only the attributes we know (HA may add or drop some in any release), None for missing ones."""
        attributes = attributes if isinstance(attributes, dict) else {}
        known = {f.name: attributes.get(f.name) for f in fields(cls) if f.name != "state"}
        return cls(state=HomeAssistantSunState.parse(state), **known)
