"""Spoken maths and unit conversions.

``to_expression("15 percent of 2400")`` -> "(15/100)*2400"; ``evaluate`` computes it with a whitelist
AST walker (numbers, + - * / % **, a few math functions) - never Python's eval.
"""
from __future__ import annotations

import ast
import math
import operator
import re

FUNCS = {"sqrt": math.sqrt, "cbrt": lambda x: math.copysign(abs(x) ** (1 / 3), x), "log": math.log10,
         "ln": math.log, "sin": lambda x: math.sin(math.radians(x)), "cos": lambda x: math.cos(math.radians(x)),
         "tan": lambda x: math.tan(math.radians(x)), "factorial": lambda x: math.factorial(int(x)), "abs": abs}
CONSTS = {"pi": math.pi, "e": math.e}
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}

_PREFIX = re.compile(r"^(?:what(?:'s| is)|whats|calculate|compute|how much is|solve|work out|evaluate|tell me|"
                     r"what do you get (?:if you|when you)|find)\s+")
_NUM = r"\d+(?:\.\d+)?"
_TOKENS = re.compile(r"\d+(?:\.\d+)?|\*\*|[+\-*/%()]|\b(?:sqrt|cbrt|factorial|ln|log|sin|cos|tan|pi|e)\b|\s+")


def to_expression(text: str) -> str | None:
    """A Python arithmetic expression for a spoken calculation, or None if it isn't one."""
    t = _PREFIX.sub("", text.strip()).strip()
    t = re.sub(r"\s+(?:equals?|is|please)$", "", t)
    t = re.sub(rf"\b({_NUM}) point (\d+)\b", r"\1.\2", t)
    t = re.sub(r"\bnegative\s+", "-", t)
    subs = [
        (rf"\b({_NUM}) percent of\b", r"(\1/100)*"),
        (rf"\b({_NUM}) percent\b", r"(\1/100)"),
        (r"\b(?:the )?square root of\b", " sqrt "), (r"\b(?:the )?cube root of\b", " cbrt "),
        (r"\b(?:the )?factorial of\b", " factorial "), (r"\b(?:the )?natural log(?:arithm)? of\b", " ln "),
        (r"\b(?:the )?log(?:arithm)? of\b", " log "), (r"\b(?:the )?(sin|cos|tan|sine|cosine|tangent) of\b", r" \1 "),
        (r"\bsine\b", "sin"), (r"\bcosine\b", "cos"), (r"\btangent\b", "tan"),
        (r"\bsquared\b", " ** 2"), (r"\bcubed\b", " ** 3"),
        (r"\bto the power(?: of)?\b|\braised to(?: the power(?: of)?)?\b|\bpower\b", " ** "),
        (r"\bplus\b|\badded to\b", " + "), (r"\bminus\b|\btake away\b", " - "),
        (r"\btimes\b|\bmultiplied by\b|\binto\b|(?<=\d) x (?=\d)", " * "),
        (r"\bdivided by\b|\bover\b", " / "), (r"\bmod(?:ulo)?\b", " % "),
    ]
    for pattern, repl in subs:
        t = re.sub(pattern, repl, t)
    t = re.sub(r"\b(sqrt|cbrt|factorial|ln|log|sin|cos|tan)\s+(-?" + _NUM + r"|pi|e)\b", r"\1(\2)", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t or _TOKENS.sub("", t).strip():     # anything left over is not maths ("the capital of france")
        return None
    if not re.search(r"\d", t) or not re.search(r"[+\-*/%]|\b(?:sqrt|cbrt|factorial|ln|log|sin|cos|tan)\(", t):
        return None
    try:
        ast.parse(t, mode="eval")
    except SyntaxError:
        return None
    return t


def evaluate(expr: str) -> float:
    def walk(n):
        if isinstance(n, ast.Expression):
            return walk(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.Name) and n.id in CONSTS:
            return CONSTS[n.id]
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](walk(n.operand))
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            a, b = walk(n.left), walk(n.right)
            if isinstance(n.op, ast.Pow) and (abs(b) > 1000 or abs(a) > 1e6):
                raise ValueError("too big")
            return _OPS[type(n.op)](a, b)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in FUNCS and len(n.args) == 1:
            x = walk(n.args[0])
            if n.func.id == "factorial" and not (0 <= x <= 170 and float(x).is_integer()):
                raise ValueError("factorial needs a whole number up to 170")
            return FUNCS[n.func.id](x)
        raise ValueError("not allowed")
    return walk(ast.parse(expr, mode="eval"))


def say_number(x: float) -> str:
    if isinstance(x, complex):
        raise ValueError("complex")
    if float(x).is_integer() and abs(x) < 1e15:
        return f"{int(x):,}".replace(",", " ") if abs(x) >= 10000 else str(int(x))
    if abs(x) >= 1e6 or abs(x) < 1e-4:
        return f"{x:.4g}".replace("e+", " times 10 to the ").replace("e-", " times 10 to the minus ")
    return f"{x:.4f}".rstrip("0").rstrip(".")


# ── Units ────────────────────────────────────────────────────────────────────

_UNIT_TABLE = {   # name: (dimension, size in the base unit), base units: metre, kilogram, litre, second, byte
    "length": {"millimetre": 0.001, "centimetre": 0.01, "metre": 1, "kilometre": 1000, "inch": 0.0254,
               "foot": 0.3048, "yard": 0.9144, "mile": 1609.344},
    "mass": {"milligram": 1e-6, "gram": 0.001, "kilogram": 1, "tonne": 1000, "ounce": 0.0283495, "pound": 0.453592},
    "volume": {"millilitre": 0.001, "litre": 1, "gallon": 3.78541, "cup": 0.24, "pint": 0.473176},
    "time": {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800, "year": 31557600},
    "data": {"byte": 1, "kilobyte": 1024, "megabyte": 1024 ** 2, "gigabyte": 1024 ** 3, "terabyte": 1024 ** 4},
    "speed": {"kilometre per hour": 1 / 3.6, "mile per hour": 0.44704, "metre per second": 1},
    "temperature": {"celsius": 0, "fahrenheit": 0, "kelvin": 0},
}
_ALIASES = {
    "mm": "millimetre", "cm": "centimetre", "m": "metre", "km": "kilometre", "kms": "kilometre", "in": "inch",
    "inches": "inch", "ft": "foot", "feet": "foot", "yd": "yard", "mi": "mile", "mg": "milligram", "g": "gram",
    "gm": "gram", "kg": "kilogram", "kgs": "kilogram", "kilo": "kilogram", "kilos": "kilogram", "ton": "tonne",
    "tons": "tonne", "oz": "ounce", "lb": "pound", "lbs": "pound", "ml": "millilitre", "l": "litre",
    "liter": "litre", "liters": "litre", "sec": "second", "secs": "second", "min": "minute", "mins": "minute",
    "hr": "hour", "hrs": "hour", "kb": "kilobyte", "mb": "megabyte", "gb": "gigabyte", "tb": "terabyte",
    "kmph": "kilometre per hour", "km per hour": "kilometre per hour", "kilometers per hour": "kilometre per hour",
    "kilometres per hour": "kilometre per hour", "mph": "mile per hour", "miles per hour": "mile per hour",
    "c": "celsius", "centigrade": "celsius", "degrees celsius": "celsius", "f": "fahrenheit",
    "degrees fahrenheit": "fahrenheit", "k": "kelvin",
}
CURRENCIES = {"dollar": "USD", "usd": "USD", "us dollar": "USD", "rupee": "INR", "inr": "INR", "indian rupee": "INR",
              "euro": "EUR", "eur": "EUR", "pound sterling": "GBP", "british pound": "GBP", "gbp": "GBP",
              "yen": "JPY", "jpy": "JPY", "dirham": "AED", "aed": "AED", "yuan": "CNY", "cny": "CNY",
              "canadian dollar": "CAD", "cad": "CAD", "australian dollar": "AUD", "aud": "AUD",
              "singapore dollar": "SGD", "sgd": "SGD"}


def unit(name: str) -> tuple[str, str] | None:
    """(dimension, canonical unit) or None. Handles plurals, US/UK spellings and abbreviations."""
    n = name.strip().removeprefix("a ").removeprefix("an ")
    n = _ALIASES.get(n, n).replace("meter", "metre").replace("liter", "litre")
    candidates = [n, n[:-1] if n.endswith("s") else n, n[:-2] if n.endswith("es") else n]
    for c in candidates:
        c = _ALIASES.get(c, c)
        for dim, table in _UNIT_TABLE.items():
            if c in table:
                return dim, c
    return None


def currency(name: str) -> str | None:
    n = name.strip().removeprefix("a ").removeprefix("an ").removeprefix("indian ").strip()
    n = {"bucks": "dollar", "rs": "rupee", "rupees": "rupee"}.get(n, n)
    return CURRENCIES.get(n) or CURRENCIES.get(n.rstrip("s")) or (CURRENCIES.get(n[:-2]) if n.endswith("es") else None)


def convert(amount: float, frm: str, to: str) -> float:
    dim_f, uf = unit(frm)
    dim_t, ut = unit(to)
    if dim_f != dim_t:
        raise ValueError(f"can't convert {uf} to {ut}")
    if dim_f == "temperature":
        c = {"celsius": amount, "fahrenheit": (amount - 32) * 5 / 9, "kelvin": amount - 273.15}[uf]
        return {"celsius": c, "fahrenheit": c * 9 / 5 + 32, "kelvin": c + 273.15}[ut]
    return amount * _UNIT_TABLE[dim_f][uf] / _UNIT_TABLE[dim_f][ut]


def plural(name: str, amount: float) -> str:
    if amount == 1 or name in ("celsius", "fahrenheit", "kelvin"):
        return name
    return {"foot": "feet", "inch": "inches"}.get(name, name.replace(" per ", "s per ") if " per " in name else name + "s")
