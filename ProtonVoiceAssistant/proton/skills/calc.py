"""Calculations, unit and currency conversion, coin / dice / random numbers."""
from __future__ import annotations

import random

import requests

from proton.nlu.maths import convert, evaluate, plural, say_number, unit
from proton.reply import Reply
from proton.skills.base import skill


@skill("calc.math")
def math_(s, intent):
    expr = intent.slots["expression"]
    try:
        value = evaluate(expr)
    except ZeroDivisionError:
        return Reply("You can't divide by zero.")
    except (ValueError, OverflowError, TypeError) as exc:
        return Reply(f"I can't work that out: {exc}." if str(exc) else "I can't work that out.")
    s.state["last_number"] = value
    return Reply(f"That's {say_number(value)}.")


@skill("calc.convert")
def convert_(s, intent):
    amount, frm, to = intent.slots["amount"], intent.slots["from"], intent.slots["to"]
    try:
        value = convert(amount, frm, to)
    except ValueError as exc:
        return Reply(f"I can't convert those: {exc}.")
    uf, ut = unit(frm)[1], unit(to)[1]
    return Reply(f"{say_number(amount)} {plural(uf, amount)} is {say_number(round(value, 4))} {plural(ut, value)}.")


@skill("calc.currency")
def currency(s, intent):
    amount, frm, to = intent.slots["amount"], intent.slots["from"], intent.slots["to"]
    try:
        rates = s.net.get_json(f"https://open.er-api.com/v6/latest/{frm}")
        rate = rates["rates"][to]
    except (requests.RequestException, KeyError):
        return Reply("I can't get exchange rates right now.")
    return Reply(f"{say_number(amount)} {frm} is about {say_number(round(amount * rate, 2))} {to}, at today's rate.")


@skill("random.coin")
def coin(s, intent):
    return Reply(f"It's {random.choice(['heads', 'tails'])}.")


@skill("random.dice")
def dice(s, intent):
    n = max(1, min(6, intent.slots.get("count", 1)))
    rolls = [random.randint(1, 6) for _ in range(n)]
    if n == 1:
        return Reply(f"You rolled a {rolls[0]}.")
    return Reply(f"You rolled {', '.join(map(str, rolls[:-1]))} and {rolls[-1]}. That's {sum(rolls)} in total.")


@skill("random.number")
def number(s, intent):
    lo, hi = sorted((intent.slots.get("low", 1), intent.slots.get("high", 100)))
    return Reply(f"{random.randint(lo, hi)}.")
