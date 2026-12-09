"""Market-structure data types."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

SwingKind = Literal["high", "low"]
SwingLabel = Literal["HH", "HL", "LH", "LL"]
StructureCharacter = Literal["bullish", "bearish", "chop", "unknown"]
StructureEventType = Literal["BOS", "CHoCH"]
BreakMode = Literal["close", "wick"]


@dataclass(frozen=True)
class Candle:
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    close_time: int | None = None

    @staticmethod
    def from_dict(row: dict[str, Any]) -> "Candle":
        return Candle(
            open_time=int(row.get("open_time") or 0),
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=float(row.get("volume") or 0.0),
            close_time=int(row["close_time"]) if row.get("close_time") is not None else None,
        )


@dataclass(frozen=True)
class SwingPoint:
    index: int
    kind: SwingKind
    price: float
    open_time: int
    label: SwingLabel | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StructureEvent:
    event_type: StructureEventType
    direction: Literal["bullish", "bearish"]
    index: int
    open_time: int
    level: float
    break_mode: BreakMode
    note: str = ""
    # HH/HL/LH/LL of the swing that was broken (place gate uses HH/LL only)
    structure_label: SwingLabel | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StructureSnapshot:
    character: StructureCharacter
    swings: tuple[SwingPoint, ...] = ()
    events: tuple[StructureEvent, ...] = ()
    last_event: StructureEvent | None = None
    last_swing_high: float | None = None
    last_swing_low: float | None = None
    invalidation: float | None = None
    pivot_n: int = 3
    break_mode: BreakMode = "close"
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "character": self.character,
            "swings": [s.as_dict() for s in self.swings],
            "events": [e.as_dict() for e in self.events],
            "last_event": self.last_event.as_dict() if self.last_event else None,
            "last_swing_high": self.last_swing_high,
            "last_swing_low": self.last_swing_low,
            "invalidation": self.invalidation,
            "pivot_n": self.pivot_n,
            "break_mode": self.break_mode,
            "notes": list(self.notes),
        }


@dataclass(frozen=True)
class MTFStructureSummary:
    direction: StructureSnapshot
    confirmation: StructureSnapshot
    agreed: bool
    bias: StructureCharacter
    reason: str
    direction_timeframe: str
    confirmation_timeframe: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "direction_timeframe": self.direction_timeframe,
            "confirmation_timeframe": self.confirmation_timeframe,
            "direction": self.direction.as_dict(),
            "confirmation": self.confirmation.as_dict(),
            "agreed": self.agreed,
            "bias": self.bias,
            "reason": self.reason,
        }
