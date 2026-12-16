"""Pure selection signals from the host's scoped, deduplicated team receipts.

Caller verifies the project, grant and exact route revision. Never pool two model IDs,
split feedback for a combined review across topics or infer a price from an ID.
"""
from collections import defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal
import math
from time import time


DEFAULT_LIMIT = 4096
MIN_SAMPLES = 3
HALF_LIFE_DAYS = 30
MAX_AGE_DAYS = 180


def validate_limit(value):
    if type(value) is not int or not 256 <= value <= DEFAULT_LIMIT:
        raise ValueError("每路输出上限须为 256 至 4096 的整数")
    return value


def _valid_rate(value):
    return (type(value) in (int, float) and 0 <= value <= 1_000_000
            and Decimal(str(value)).as_tuple().exponent >= -6)


def _valid_price(price):
    return isinstance(price, dict) and price.keys() == {"input", "output"} and all(map(_valid_rate, price.values()))


def validate_prices(prices, allowed_ids):
    if not isinstance(prices, dict) or not set(prices).issubset(allowed_ids):
        raise ValueError("单价只能提供给本轮明确授权的模型")
    if not all(map(_valid_price, prices.values())):
        raise ValueError("每百万输入及输出 Token 的美元单价均须在 0 到 1000000 之间，最多六位小数")
    return {mid:dict(rate) for mid,rate in prices.items()}


def _measured(inputs, outputs, estimated):
    return (estimated is False and type(inputs) is int and type(outputs) is int
            and 0 <= inputs < 2**53 and 0 <= outputs < 2**53 and inputs + outputs > 0)


def cost_usd(price, input_tokens, output_tokens, estimated=False):
    """Simple USD comparison at user-entered rates. Not an invoice or a spending limit."""
    if not _measured(input_tokens, output_tokens, estimated) or not _valid_price(price):
        return None
    return float((Decimal(str(price["input"])) * input_tokens +
                  Decimal(str(price["output"])) * output_tokens) / 1_000_000)


@dataclass(frozen=True)
class Evidence:
    count: int = 0
    successes: int = 0
    ratings: int = 0
    weighted_rating: float | None = None
    recent: bool = False
    quality: int = 0
    measured: int = 0
    delivery_rate: float | None = None
    tokens: float | None = None
    cost: float | None = None

    def explain(self):
        if self.count < MIN_SAMPLES:
            return f"同主题有效记录 {self.count} 次，不足 {MIN_SAMPLES} 次，沿用默认分配依据"
        if not self.recent:
            return f"同主题 {self.count} 次记录的近期权重不足，不参与比较"
        text = f"同主题近 {MAX_AGE_DAYS} 天已判定的 {self.count} 次中交付回复 {self.successes} 次，近期权重更高"
        if self.weighted_rating is not None:
            text += f"，{self.ratings} 次人工反馈加权均分 {self.weighted_rating:.1f}/5"
        elif self.ratings:
            text += f"，{self.ratings} 次人工反馈未达样本或时效门槛"
        else:
            text += "，未评价"
        if self.measured < self.count:
            text += f"，用量未知或估算 {self.count-self.measured} 次"
        if self.cost is not None:
            text += "，同等条件下按每次交付的实报用量（含失败）和本轮单价比价"
        elif self.tokens is not None:
            text += "，未比价，仅比较每次交付的实报 Token（含失败）"
        return text


def _eligible(row, allowed, now):
    if not isinstance(row, dict) or type(row.get("success")) is not bool:
        return False
    if not isinstance(row.get("model"), str) or row["model"] not in allowed:
        return False
    stamp = row.get("timestamp")
    if type(stamp) not in (int, float) or not now - MAX_AGE_DAYS * 86400 <= stamp <= now:
        return False
    topics = row.get("topics")
    return isinstance(topics, (list, tuple)) and all(isinstance(t, str) for t in topics)


def _average(pairs, *, prior=0):
    """At least three observations and a combined weight of one recent observation."""
    weight = math.fsum(w for w, _ in pairs)
    if len(pairs) < MIN_SAMPLES or weight < 1:
        return None
    return math.fsum(w * value for w, value in pairs) / (weight + prior)


def _usage(rows, successes, price):
    """Charge all measured attempts to delivered replies. Never reward short failures."""
    tokens, costs = [], []
    for weight, row in rows:
        inputs, outputs = row.get("inputTokens"), row.get("outputTokens")
        if _measured(inputs, outputs, row.get("estimated")):
            tokens.append(weight * (inputs + outputs))
            if (cost := cost_usd(price, inputs, outputs)) is not None:
                costs.append(weight * cost)
    delivered = math.fsum(w for w,_ in successes)
    if len(tokens) != len(rows) or len(successes) < MIN_SAMPLES or delivered < 1:
        return len(tokens), None, None
    cost = math.fsum(costs)/delivered if len(costs) == len(rows) else None
    return len(tokens), math.fsum(tokens)/delivered, cost


def _summarize(rows, price):
    successes = [(w, row) for w,row in rows if row["success"]]
    outcomes = [(w, 1 if row["success"] else -1) for w,row in rows]
    ratings = [(w, (row["rating"] - 3) / 2) for w,row in successes
               if type(row.get("rating")) is int and 1 <= row["rating"] <= 5]
    measured, tokens, cost = _usage(rows, successes, price)
    # Three neutral pseudo-observations shrink small samples. Feedback counts twice
    # as much as delivery, since an unhelpful but complete answer is still a failure.
    stability = _average(outcomes, prior=MIN_SAMPLES)
    usefulness = _average(ratings, prior=MIN_SAMPLES) or 0
    quality = round(20 * ((stability or 0) + 2 * usefulness) / 3)
    mean = _average(ratings)
    outcome = _average(outcomes)
    return Evidence(count=len(rows), successes=len(successes), ratings=len(ratings), recent=stability is not None,
                    weighted_rating=3 + 2 * mean if mean is not None else None,
                    quality=quality, delivery_rate=(1 + outcome)/2 if outcome is not None else None,
                    measured=measured, tokens=tokens, cost=cost)


def _comparable(observations):
    # Equal rounded scores can mask different delivery rates, or no ratings at all.
    profiles = {(v.quality, v.delivery_rate, v.weighted_rating) for v in observations.values()}
    return len(observations) > 1 and len(profiles) == 1 and all(
        v.tokens is not None for v in observations.values())


def compare(history, topics, ids, prices, *, now=None):
    """Return per-topic, per-channel evidence. No web calls, disk access or trial requests."""
    now = time() if now is None else now
    buckets = defaultdict(list)
    for row in history:
        if _eligible(row, ids, now):
            age = (now - row["timestamp"]) / 86400
            weight = 2 ** (-age / HALF_LIFE_DAYS)
            buckets[tuple(sorted(row["topics"])), row["model"]].append((weight, row))
    result = []
    for group in topics:
        key = tuple(sorted(group))
        observations = {mid:_summarize(buckets[key, mid], prices.get(mid)) for mid in ids}
        # Never turn an unknown bill or a missing receipt into a zero-price advantage.
        if not _comparable(observations):
            observations = {mid:replace(v, cost=None, tokens=None) for mid,v in observations.items()}
        elif any(v.cost is None for v in observations.values()):
            observations = {mid:replace(v, cost=None) for mid,v in observations.items()}
        result.append(observations)
    return result
