"""Clause numbering: (a), (i), (A), (1) and how each one continues."""

from typing import Literal

Style = Literal["lower", "roman", "upper", "digit"]
ROMAN_VALUES = (("x", 10), ("ix", 9), ("v", 5), ("iv", 4), ("i", 1))


def to_roman(number: int) -> str:
    result = ""
    for symbol, value in ROMAN_VALUES:
        while number >= value:
            result += symbol
            number -= value
    return result


ROMAN_NUMBERS = {to_roman(number): number for number in range(1, 40)}


def readings(label: str) -> dict[Style, int]:
    """Every way to read a label. 'i' is both the ninth letter and roman one."""
    result: dict[Style, int] = {}
    if label.isdigit():
        result["digit"] = int(label)
    elif len(set(label)) == 1:  # a, b ... z, aa, bb
        position = 26 * (len(label) - 1) + ord(label[0].lower()) - ord("a") + 1
        result["lower" if label.islower() else "upper"] = position
    if label in ROMAN_NUMBERS:
        result["roman"] = ROMAN_NUMBERS[label]
    return result
