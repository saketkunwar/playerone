"""Units: reading "6 inch" and showing it in the owner's chosen system.

The owner's own unit is always kept. Metric is the default display (the owner's decision), shown
beside what was said: "6 in (15.2 cm)". Conversion is a fixed table, never the model's arithmetic.
"""

from __future__ import annotations

import re
from typing import NamedTuple

# name -> (dimension, size of the unit in the dimension's base unit, short name)
# Base units: metre, kilogram, litre, second. Temperature is handled apart (it has an offset).
_TABLE: dict[str, tuple[str, float, str]] = {}


def _add(dimension: str, factor: float, short: str, *names: str) -> None:
    for name in (short, *names):
        _TABLE[name.lower()] = (dimension, factor, short)


_add("length", 0.001, "mm", "millimeter", "millimeters", "millimetre", "millimetres")
_add("length", 0.01, "cm", "centimeter", "centimeters", "centimetre", "centimetres")
_add("length", 1.0, "m", "meter", "meters", "metre", "metres")
_add("length", 1000.0, "km", "kilometer", "kilometers", "kilometre", "kilometres")
_add("length", 0.0254, "in", "inch", "inches")
_add("length", 0.3048, "ft", "foot", "feet")
_add("length", 0.9144, "yd", "yard", "yards")
_add("mass", 0.001, "g", "gram", "grams", "gramme", "grammes")
_add("mass", 1.0, "kg", "kilo", "kilos", "kilogram", "kilograms")
_add("mass", 0.45359237, "lb", "lbs", "pound", "pounds")
_add("mass", 0.028349523125, "oz", "ounce", "ounces")
_add("volume", 0.001, "ml", "milliliter", "milliliters", "millilitre", "millilitres")
_add("volume", 1.0, "l", "liter", "liters", "litre", "litres")
_add("time", 1.0, "s", "sec", "secs", "second", "seconds")
_add("time", 60.0, "min", "mins", "minute", "minutes")
_add("time", 3600.0, "h", "hr", "hrs", "hour", "hours")

_TEMPERATURE = {
    "c": "°C", "°c": "°C", "celsius": "°C", "centigrade": "°C", "degrees celsius": "°C",
    "f": "°F", "°f": "°F", "fahrenheit": "°F", "degrees fahrenheit": "°F",
}

# Longest names first so "inches" is not read as "in".
_NAMES = sorted([*_TABLE, *_TEMPERATURE], key=len, reverse=True)
_QUANTITY = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:-\s*)?(" + "|".join(re.escape(n) for n in _NAMES) + r")(?![A-Za-z])"
    r'|(?<![\w.])(\d+(?:\.\d+)?)\s*(["\u201d\u2033\'\u2032])',
    re.IGNORECASE,
)


_NOT_UNIT_AFTER_IN = re.compile(
    r"\s+(?:the|a|an|my|our|your|his|her|their|this|that|it|total|all|order|case|front|back|there|here|"
    r"nepal|india|[a-z]+ing)\b",
    re.IGNORECASE,
)


class Quantity(NamedTuple):
    value: float
    unit: str  # the short name: in, cm, kg, °C
    dimension: str  # length, mass, volume, time or temperature
    start: int
    end: int


def canonical(name: str) -> str | None:
    """The short name of a unit word ("inches" gives "in"), or None."""
    key = name.strip().lower()
    if key in _TABLE:
        return _TABLE[key][2]
    return _TEMPERATURE.get(key)


def dimension_of(unit: str) -> str | None:
    key = unit.lower()
    if key in _TABLE:
        return _TABLE[key][0]
    return "temperature" if unit in ("°C", "°F") else None


def find_quantities(text: str) -> list[Quantity]:
    """Every "number unit" in the text, in order. Bare numbers are not quantities."""
    found: list[Quantity] = []
    for match in _QUANTITY.finditer(text):
        if match.group(1) is not None:
            number, word = float(match.group(1)), match.group(2)
            if word.lower() in ("c", "f", "°c", "°f") and not _after_degree_or_digit(text, match):
                continue
            short = canonical(word)
            if word.lower() == "in" and _NOT_UNIT_AFTER_IN.match(text, match.end()):
                continue  # "5 in the morning", "5 in total": a preposition, not inches
        else:
            number, mark = float(match.group(3)), match.group(4)
            short = "in" if mark in ('"', "\u201d", "\u2033") else "ft"
        if short is None:
            continue
        dim = dimension_of(short)
        if dim is None:
            continue
        found.append(Quantity(number, short, dim, match.start(), match.end()))
    return found


def _after_degree_or_digit(text: str, match: re.Match[str]) -> bool:
    """A bare "c" or "f" after a number is a temperature only when written with a degree sign."""
    return "°" in match.group(0)


def to_base(value: float, unit: str) -> float:
    """The value in the dimension's base unit (metres, kilograms, litres, seconds, degrees Celsius)."""
    if unit == "°F":
        return (value - 32.0) * 5.0 / 9.0
    if unit == "°C":
        return value
    return value * _TABLE[unit.lower()][1]


def convert(value: float, unit: str, target: str) -> float:
    """``value`` in ``unit`` expressed in ``target``. Both must be of one dimension."""
    if dimension_of(unit) != dimension_of(target) or dimension_of(unit) is None:
        raise ValueError(f"cannot convert {unit} to {target}")
    base = to_base(value, unit)
    if target == "°F":
        return base * 9.0 / 5.0 + 32.0
    if target == "°C":
        return base
    return base / _TABLE[target.lower()][1]


def metric_unit(value: float, unit: str) -> str:
    """The metric unit a value reads best in: cm below a metre, m above, g below a kilo."""
    dim = dimension_of(unit)
    base = abs(to_base(value, unit))
    if dim == "length":
        return "mm" if base < 0.01 else "cm" if base < 1.0 else "m" if base < 1000.0 else "km"
    if dim == "mass":
        return "g" if base < 1.0 else "kg"
    if dim == "volume":
        return "ml" if base < 1.0 else "l"
    if dim == "time":
        return "s" if base < 60.0 else "min" if base < 3600.0 else "h"
    return "°C"


_METRIC = {"mm", "cm", "m", "km", "g", "kg", "ml", "l", "°C", "s", "min", "h"}


def is_metric(unit: str) -> bool:
    return unit in _METRIC


def number_text(value: float) -> str:
    """12.0 gives "12", 15.24 gives "15.2"."""
    rounded = round(value, 1) if abs(value) < 100 else round(value)
    return f"{rounded:g}"


def show(value: float, unit: str, system: str = "metric") -> str:
    """The owner's words and the display system together: "6 in (15.2 cm)".

    A value already in the display system is shown as said. ``system`` is "metric" (the default),
    "imperial" or "as_said".
    """
    said = f"{number_text(value)} {unit}"
    if system == "as_said" or dimension_of(unit) in (None, "time"):
        return said
    if system == "metric":
        if is_metric(unit):
            return said
        target = metric_unit(value, unit)
    else:
        if not is_metric(unit):
            return said
        target = _imperial_unit(value, unit)
    return f"{said} ({number_text(convert(value, unit, target))} {target})"


def _imperial_unit(value: float, unit: str) -> str:
    dim = dimension_of(unit)
    base = abs(to_base(value, unit))
    if dim == "length":
        return "in" if base < 0.9144 else "ft" if base < 1609.0 else "yd"
    if dim == "mass":
        return "oz" if base < 0.45359237 else "lb"
    if dim == "volume":
        return "ml" if base < 1.0 else "l"
    return "°F"


def spoken(unit: str) -> str:
    """How a unit is said aloud: "in" is "inches", "cm" is "centimetres"."""
    return {
        "mm": "millimetres", "cm": "centimetres", "m": "metres", "km": "kilometres", "in": "inches",
        "ft": "feet", "yd": "yards", "g": "grams", "kg": "kilograms", "lb": "pounds", "oz": "ounces",
        "ml": "millilitres", "l": "litres", "s": "seconds", "min": "minutes", "h": "hours",
        "°C": "degrees Celsius", "°F": "degrees Fahrenheit",
    }.get(unit, unit)
