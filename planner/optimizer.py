"""Continuous fuel purchases, expressed internally in miles of remaining range."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from itertools import accumulate

from .errors import PlanError
from .routing import Candidate

RANGE = 500
MPG = 10


@dataclass(frozen=True)
class State:
    cost: float
    fuel: float
    path: tuple[int, ...]


def choose(candidates: list[Candidate], distance: float, capacity=RANGE):
    """Solve the forward corridor model, including a return spur for each visited pump.

    At a paid stop, fill if the next purchase is dearer. Otherwise arrive there
    empty. Any other amount can be shifted between the two stops at no higher
    cost. If no purchase is needed, bypassing the stop also saves its detour.
    Thus only zero and residuals from a full tank need to be stored.
    """
    if distance <= capacity:
        return []
    locations = [0.0, *(c.position for c in candidates), distance]
    spurs = [0, *(c.spur for c in candidates), 0]
    prices = [0, *(float(c.station.price) for c in candidates), 0]
    finish = len(locations) - 1
    arrivals = [{} for _ in locations]
    arrivals[0][capacity] = State(0, capacity, ())
    for i in range(finish):
        if not arrivals[i]:
            continue
        for j in range(i + 1, finish + 1):
            along = locations[j] - locations[i] + spurs[i]
            if along > capacity:
                break
            leg = along + spurs[j]
            if leg > capacity:
                continue
            target = capacity if i == 0 or prices[i] < prices[j] else leg
            remaining = target - leg
            for prev in arrivals[i].values():
                if i and prev.fuel >= target:
                    continue
                cost = prev.cost + (target - prev.fuel) * prices[i] / MPG
                old = arrivals[j].get(remaining)
                if old is None or (cost, len(prev.path) + 1) < (
                    old.cost,
                    len(old.path),
                ):
                    arrivals[j][remaining] = State(cost, remaining, prev.path + (j,))
    if not arrivals[-1]:
        return None
    best = min(arrivals[-1].values(), key=lambda state: (state.cost, len(state.path)))
    return [candidates[i - 1] for i in best.path[:-1]]


def money(amount):
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def purchases(legs, prices):
    """Re-optimize quantities for measured road legs. The destination has zero price."""
    if len(prices) != len(legs) or any(d > RANGE or d < 0 for d in legs):
        raise PlanError(
            "range_exceeded", "No verified route keeps every leg within 500 miles.", 422
        )
    miles = [Decimal(str(d)) for d in legs]
    positions = list(accumulate(miles, initial=Decimal(0)))
    prices = [*prices, Decimal(0)]
    fuel = Decimal(0)
    result = []
    for i, leg in enumerate(miles):
        # Depart with one tank or the trip requirement, whichever is smaller.
        target = min(Decimal(RANGE), positions[-1] - positions[i])
        if i:
            for j in range(i + 1, len(prices)):
                gap = positions[j] - positions[i]
                if gap > RANGE:
                    break
                if prices[j] <= prices[i]:
                    target = gap
                    break
        buy = max(Decimal(0), target - fuel) / MPG
        result.append((buy, money(buy * prices[i]), fuel / MPG))
        fuel += buy * MPG - leg
    return result
