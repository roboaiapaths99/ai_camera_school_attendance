"""Shared framework-neutral detection value objects."""
from dataclasses import dataclass


@dataclass
class BoundingBox:
    """One detected object in pixel coordinates."""

    x1: int
    y1: int
    x2: int
    y2: int
    confidence: float
    label: str = "person"
