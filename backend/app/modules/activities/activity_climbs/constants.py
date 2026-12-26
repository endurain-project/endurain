"""The grading scales a climb can be graded on, and the grades of each.

The codes are the FIT profile's: ``climb_grading_scale`` and the ``*_grading_scale`` type of each scale, published in
Garmin's FIT SDK since profile 21.217 (https://github.com/garmin/fit-python-sdk). They are listed here because
``fitdecode`` ships an older profile without them.
"""

from core.stored_enum import StoredStrEnum


class ClimbGradeScale(StoredStrEnum):
    """The scale a climb's grade is on; ``stored`` is the FIT ``climb_grading_scale`` code the database keeps.

    Attributes:
        YDS: Yosemite Decimal System.
        UIAA: UIAA.
        FRENCH: French sport grades.
        BRITISH_ADJECTIVAL: The adjectival part of a British trad grade.
        BRITISH_TECHNICAL: The technical part of a British trad grade.
        EWBANK: Ewbank, used in Australia, New Zealand and South Africa.
        BRAZILIAN: Brazilian.
        SAXON: Saxon.
        VERMIN: Vermin, the V-scale of bouldering.
        FONT: Fontainebleau, for bouldering.
        DANKYU: Dankyu, the Japanese scale of bouldering.
        YDS_PM: Yosemite Decimal System with plus and minus grades.
    """

    YDS = ("yds", 0)
    UIAA = ("uiaa", 1)
    FRENCH = ("french", 2)
    BRITISH_ADJECTIVAL = ("british_adjectival", 3)
    BRITISH_TECHNICAL = ("british_technical", 4)
    EWBANK = ("ewbank", 5)
    BRAZILIAN = ("brazilian", 6)
    SAXON = ("saxon", 7)
    VERMIN = ("vermin", 8)
    FONT = ("font", 9)
    DANKYU = ("dankyu", 10)
    YDS_PM = ("yds_pm", 11)


#: The YDS grades by FIT code: the plain and letter grades first, then the minus and plus grades added after them.
_YDS_GRADES = (
    *(f"5.{number}" for number in range(1, 10)),
    *(f"5.{number}{letter}" for number in range(10, 16) for letter in ("", "a", "b", "c", "d")),
    *(f"5.{number}{sign}" for number in range(1, 16) for sign in ("-", "+")),
)

#: Where a suffix places a YDS grade among those of its number: a minus grade spans a and b, a plain one b and c, and
#: a plus one c and d.
_YDS_SUFFIX_ORDER = ("-", "a", "b", "", "c", "d", "+")


def _yds_order(grade: str) -> tuple[int, int]:
    """Return what a YDS grade sorts by, easiest first.

    Args:
        grade: The grade, such as ``5.10a``.

    Returns:
        Its number and the place of its suffix.
    """
    number = grade.removeprefix("5.").rstrip("abcd+-")
    return int(number), _YDS_SUFFIX_ORDER.index(grade.removeprefix(f"5.{number}"))


#: The grades of each scale by FIT code, as climbers write them. A scale absent here has no grades in the profile's
#: ``split`` message (``yds_pm``), so its grades are not named.
_GRADES: dict[ClimbGradeScale, tuple[str, ...]] = {
    ClimbGradeScale.YDS: _YDS_GRADES,
    ClimbGradeScale.UIAA: (
        *("I", "II", "III", "IV-", "IV", "IV+", "V-", "V", "V+", "VI-", "VI", "VI+", "VII-", "VII"),
        *("VII+", "VIII-", "VIII", "VIII+", "IX-", "IX", "IX+", "X-", "X", "X+", "XI-", "XI", "XI+"),
        "XII-",
    ),
    ClimbGradeScale.FRENCH: (
        *("1", "2", "3", "4a", "4b", "4c", "5a", "5b", "5c", "6a", "6a+", "6b", "6b+", "6c", "6c+", "7a"),
        *("7a+", "7b", "7b+", "7c", "7c+", "8a", "8a+", "8b", "8b+", "8c", "8c+", "9a", "9a+", "9b"),
    ),
    ClimbGradeScale.BRITISH_ADJECTIVAL: (
        *("M", "D", "HD", "VD", "MS", "S", "HS", "MVS", "VS", "HVS", "E1", "E2", "E3", "E4", "E5", "E6"),
        *("E7", "E8", "E9", "E10", "E11"),
    ),
    ClimbGradeScale.BRITISH_TECHNICAL: (
        *("1", "2", "3"),
        *(f"{number}{letter}" for number in range(4, 8) for letter in ("a", "b", "c")),
    ),
    ClimbGradeScale.EWBANK: tuple(str(number) for number in range(4, 39)),
    ClimbGradeScale.BRAZILIAN: (
        *("2", "3", "3c", "4", "5a", "5b", "5c", "6a", "6b", "6c", "7a", "7b", "7c", "8a", "8b", "8c"),
        *("9a", "9b", "9c", "10a", "10b", "10c", "11a", "11b", "11c", "12a", "12b"),
    ),
    ClimbGradeScale.SAXON: (
        *("I", "II", "III", "IV", "V", "VI"),
        *(f"{number}{letter}" for number in ("VII", "VIII", "IX", "X", "XI", "XII") for letter in ("a", "b", "c")),
    ),
    ClimbGradeScale.VERMIN: ("VB", *(f"V{number}" for number in range(18))),
    ClimbGradeScale.FONT: (
        *("1", "2", "3", "4", "4+", "5", "5+", "6A", "6A+", "6B", "6B+", "6C", "6C+", "7A", "7A+", "7B"),
        *("7B+", "7C", "7C+", "8A", "8A+", "8B", "8B+", "8C", "8C+", "9A"),
    ),
    ClimbGradeScale.DANKYU: (
        *(f"{number} kyu" for number in range(7, 0, -1)),
        *(f"{number} dan" for number in range(1, 6)),
    ),
}

#: The rank of each YDS code, whose codes are not in order of difficulty; the codes of every other scale are.
_YDS_RANKS = {
    code: rank
    for rank, code in enumerate(sorted(range(len(_YDS_GRADES)), key=lambda code: _yds_order(_YDS_GRADES[code])))
}


def grade_name(scale: ClimbGradeScale | None, code: int | None) -> str | None:
    """Return a grade as climbers write it.

    Args:
        scale: The scale, ``None`` when unknown.
        code: The grade's FIT code within the scale, ``None`` when unknown.

    Returns:
        The grade, such as ``V5`` or ``6a+``; ``None`` when the scale names no such grade.
    """
    if scale is None or code is None:
        return None
    grades = _GRADES.get(scale, ())
    return grades[code] if 0 <= code < len(grades) else None


def grade_rank(scale: ClimbGradeScale | None, code: int | None) -> int | None:
    """Return the place of a grade within its scale, easiest first.

    Args:
        scale: The scale, ``None`` when unknown.
        code: The grade's FIT code within the scale, ``None`` when unknown.

    Returns:
        The place, from 0; ``None`` when the scale names no such grade.
    """
    if code is None or grade_name(scale, code) is None:
        return None
    return _YDS_RANKS[code] if scale is ClimbGradeScale.YDS else code
