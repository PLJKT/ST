# -*- coding: utf-8 -*-
"""纪律告警策略：缓冲带 + 只推「变坏」+ 每周汇总。

12-12 → 12-23 推了 7 次「纪律超限」，原因是「2% 法则」在 2.0% 上下来回跳，
超限项在 5 项和 6 项之间切换，每次都被当成新情况。现在：
- 每条规则有自己的「生效级别」（pass / warn / danger），存在 last_status.json 里跨天保留；
- 升级（变坏）要越过阈值再多 BAND（默认阈值的 10%）才算；降级（好转）要回到阈值以内再多 BAND 才算；
  在缓冲带里来回波动，级别保持不变 → 不推送；
- 只有升级会即时推送；好转和持续超限放进每周汇总（周一第一次成功同步时推一次）。
"""
from __future__ import annotations

BAND = 0.10
ORDER = {"pass": 0, "warn": 1, "danger": 2}
ABS_MARGIN = {"expectancy": 5.0}      # 阈值为 0 的规则用绝对缓冲（USD/笔）


def _margin(key: str, th: float) -> float:
    if not th:
        return ABS_MARGIN.get(key, 0.0)
    return abs(th) * BAND


def _beyond(rule, th) -> bool:
    v, m = rule.get("value"), _margin(rule["key"], th)
    return (v <= th - m) if rule.get("lower_is_worse") else (v >= th + m)


def _inside(rule, th) -> bool:
    v, m = rule.get("value"), _margin(rule["key"], th)
    return (v > th + m) if rule.get("lower_is_worse") else (v < th - m)


def effective(rule: dict, prev: str | None) -> str:
    raw = rule.get("status")
    if raw not in ORDER:
        return raw                                   # info 之类不参与
    if prev not in ORDER or rule.get("value") is None or rule.get("limit_value") is None:
        return raw
    th = {"warn": rule["limit_value"], "danger": rule.get("hard_value", rule["limit_value"])}
    if ORDER[raw] > ORDER[prev]:                     # 想升级：逐级检查是否真的越过阈值 + 缓冲
        for lvl in ("danger", "warn"):
            if ORDER[lvl] > ORDER[prev] and ORDER[lvl] <= ORDER[raw] and _beyond(rule, th[lvl]):
                return lvl
        return prev
    if ORDER[raw] < ORDER[prev]:                     # 想降级：必须回到当前级别阈值以内 + 缓冲
        return raw if _inside(rule, th[prev]) else prev
    return raw


def evaluate(rules: list[dict], prev_state: dict | None) -> dict:
    """返回 {state, escalated, improved, active}。prev_state 为空（首次）时不判升级，避免一上线就推一遍。"""
    prev_state = prev_state or {}
    first = not prev_state
    state, up, down, active = {}, [], [], []
    for r in rules:
        if r.get("status") not in ORDER:
            continue
        p = prev_state.get(r["key"])
        lvl = effective(r, p) if p else r["status"]
        state[r["key"]] = lvl
        if not first and p in ORDER and ORDER[lvl] > ORDER[p]:
            up.append({**r, "from": p, "to": lvl})
        elif not first and p in ORDER and ORDER[lvl] < ORDER[p]:
            down.append({**r, "from": p, "to": lvl})
        if lvl != "pass":
            active.append({**r, "effective": lvl})
    return {"state": state, "escalated": up, "improved": down, "active": active, "first": first}


def line(r: dict) -> str:
    lvl = r.get("effective") or r.get("to") or r.get("status")
    icon = "⛔" if lvl == "danger" else "⚠️" if lvl == "warn" else "✅"
    return f"{icon} {r['label']}：{r['actual']}（上限 {r['limit']}）"
