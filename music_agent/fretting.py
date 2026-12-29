"""指法排序：列舉弦格候選，以 beam search 找出移把少、跨度小、延音不被切斷的排法。"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations

from .models import PITCH_EXEMPT, Note, PositionHint, TabSettings, TimeRange

CHORD_MS = 35  # 起音相差在此以內視為同時發聲
BEAM = 24
CANDS = 16

Pos = tuple[int, int]  # (string, fret)


def candidates(midi: int, s: TabSettings) -> list[Pos]:
    """能發出這個音的所有弦格。fret 相對於 Capo。"""
    out = []
    for string in range(1, 7):
        fret = midi - s.open_midi(string)
        if 0 <= fret and fret + s.capo <= s.max_fret:
            out.append((string, fret))
    return out


def pitch_matches(note: Note, s: TabSettings) -> bool:
    if note.midi is None or note.string is None or note.fret is None or note.technique in PITCH_EXEMPT:
        return True
    return s.open_midi(note.string) + note.fret == note.midi


def in_locked_range(note: Note, ranges: list[TimeRange]) -> bool:
    return any(note.start_ms < r.end_ms and note.end_ms > r.start_ms for r in ranges)


@dataclass
class Result:
    assigned: dict[str, Pos] = field(default_factory=dict)
    unsolved: dict[str, str] = field(default_factory=dict)  # note id → 原因


@dataclass
class _State:
    cost: float
    hand: float | None
    ring: tuple[tuple[int, int], ...]  # 每條弦 (結束時間, 格)
    choice: dict[str, Pos] | None = None
    prev: "_State | None" = None


def _groups(notes: list[Note]) -> list[list[Note]]:
    groups: list[list[Note]] = []
    for n in sorted(notes, key=lambda n: (n.start_ms, n.midi or 0)):
        if groups and n.start_ms - groups[-1][0].start_ms <= CHORD_MS:
            groups[-1].append(n)
        else:
            groups.append([n])
    return groups


def _span(frets: list[int]) -> int:
    pressed = [f for f in frets if f > 0]
    return max(pressed) - min(pressed) if pressed else 0


def _playable(shape: list[Pos], max_span: int) -> bool:
    pressed = [f for _, f in shape if f > 0]
    if _span(pressed) > max_span:
        return False
    # 超過四個按弦點時，最低格必須能用食指封閉
    return len(pressed) <= 4 or len(pressed) - pressed.count(min(pressed)) <= 3


def _shapes(free: list[Note], fixed: list[Pos], s: TabSettings) -> list[dict[str, Pos]]:
    """free 每個音各選一條不重複的弦，且整體可按。"""
    options = [(n.id, candidates(n.midi, s)) for n in free if n.midi is not None]
    options.sort(key=lambda o: len(o[1]))
    out: list[dict[str, Pos]] = []

    def walk(i: int, chosen: dict[str, Pos], used: set[int]) -> None:
        if i == len(options):
            out.append(dict(chosen))
            return
        nid, cands = options[i]
        for pos in cands:
            if pos[0] in used:
                continue
            chosen[nid] = pos
            if _playable([*chosen.values(), *fixed], s.max_span):
                walk(i + 1, chosen, used | {pos[0]})
            del chosen[nid]

    walk(0, {}, {p[0] for p in fixed})
    return out


def _shape_cost(frets: list[int], s: TabSettings, hint: int | None) -> float:
    pressed = [f for f in frets if f > 0]
    opens = len(frets) - len(pressed)
    cost = {"prefer": -0.6, "neutral": -0.1, "avoid": 0.8}[s.open_strings] * opens
    # 沒有其他理由時留在低把位，第 7 格以上再加重
    cost += 0.2 * sum(pressed) + 0.3 * sum(max(0, f - 7) for f in pressed)
    cost += 0.7 * max(0, _span(pressed) - 2)
    if hint is not None and pressed:
        cost += 1.2 * max(0.0, abs(sum(pressed) / len(pressed) - hint) - 1.5)
    return cost


def arrange(
    notes: list[Note], s: TabSettings, hints: list[PositionHint] | None = None,
    mutable: set[str] | None = None,
) -> Result:
    """只為 mutable 內的音選弦格；其餘音當作固定上下文。無解時不刪音，回報原因。"""
    res = Result()
    usable: list[Note] = []
    for n in notes:
        can_move = mutable is None or n.id in mutable
        if n.technique in PITCH_EXEMPT:
            can_move = False  # 推弦、泛音不套用音高公式，保留原值待人工核對
        if can_move:
            if n.midi is None:
                res.unsolved[n.id] = "缺少音高，無法排指法"
                continue
            if not candidates(n.midi, s):
                res.unsolved[n.id] = "目前的調弦與 Capo 彈不出這個音"
                continue
            usable.append(n)
        elif n.string is not None and n.fret is not None:
            usable.append(n)

    states = [_State(0.0, None, ((0, 0),) * 6)]
    prev_onset: int | None = None
    for group in _groups(usable):
        onset = group[0].start_ms
        free = [n for n in group if (mutable is None or n.id in mutable) and n.technique not in PITCH_EXEMPT]
        fixed_notes = [n for n in group if n not in free]
        fixed = [(n.string, n.fret) for n in fixed_notes]
        shapes = _shapes(free, fixed, s)
        if free and not shapes:
            shapes = _drop_fewest(free, fixed, s, res)
        hint = next((h.fret for h in hints or [] if h.start_ms <= onset < h.end_ms), None)
        scored = sorted(
            ((_shape_cost([f for _, f in [*sh.values(), *fixed]], s, hint), i, sh) for i, sh in enumerate(shapes)),
            key=lambda t: t[:2],
        )[:CANDS]
        ends = {n.id: n.end_ms for n in group}
        gap = max(1, onset - prev_onset) if prev_onset is not None else 1000
        haste = 0.35 + 0.65 * min(1.0, 250 / gap)

        nxt: dict[tuple, _State] = {}
        for st in states:
            for base, _, sh in scored:
                placed = [(p, ends[i]) for i, p in sh.items()] + [
                    ((n.string, n.fret), n.end_ms) for n in fixed_notes
                ]
                pressed = [p[1] for p, _ in placed if p[1] > 0]
                hand = min(pressed) if pressed else st.hand
                cost = st.cost + base
                if pressed and st.hand is not None:
                    cost += haste * abs(hand - st.hand)
                ring = list(st.ring)
                new_strings = {p[0] for p, _ in placed}
                for i, (end, fret) in enumerate(st.ring):
                    left = end - onset
                    if left <= 60:
                        continue
                    if i + 1 in new_strings:
                        cost += 0.6 * min(left, 1000) / 1000  # 延音被同弦新音切斷
                    elif fret > 0 and pressed and _span([*pressed, fret]) > s.max_span:
                        cost += 0.4 * min(left, 1000) / 1000  # 手移走，延音按不住
                for (string, fret), end in placed:
                    ring[string - 1] = (end, fret)
                key = (hand, tuple(r[1] if r[0] > onset else -1 for r in ring))
                if key not in nxt or cost < nxt[key].cost:
                    nxt[key] = _State(cost, hand, tuple(ring), sh, st)
        states = sorted(nxt.values(), key=lambda x: x.cost)[:BEAM]
        prev_onset = onset

    node: _State | None = states[0]
    while node:
        if node.choice:
            res.assigned.update(node.choice)
        node = node.prev
    return res


def _drop_fewest(free: list[Note], fixed: list[Pos], s: TabSettings, res: Result) -> list[dict[str, Pos]]:
    """同時發聲的音無法全部按到：留下最多可彈的音，其餘標示衝突（音符本身不刪）。"""
    ordered = sorted(free, key=lambda n: -(n.confidence if n.confidence is not None else 1))[:9]
    for keep in range(min(len(ordered), 6), 0, -1):
        for combo in combinations(ordered, keep):
            if len(combo) == len(free):
                continue
            if shapes := _shapes(list(combo), fixed, s):
                kept = {n.id for n in combo}
                for n in free:
                    if n.id not in kept:
                        res.unsolved[n.id] = f"和同時的音無法一起按（跨度上限 {s.max_span} 格或弦數不足）"
                return shapes
    for n in free:
        res.unsolved[n.id] = "和鎖定的音衝突，沒有可用的弦格"
    return [{}]


def find_issues(
    notes: list[Note], s: TabSettings, locked: list[TimeRange] | None = None
) -> list[dict]:
    """即時檢查目前的譜。只回報，不修改。"""
    issues: list[dict] = []

    def add(n: Note, kind: str, message: str) -> None:
        issues.append({"note_id": n.id, "start_ms": n.start_ms, "kind": kind, "message": message})

    for n in notes:
        held = "（已鎖定，原值保留）" if n.locked or in_locked_range(n, locked or []) else ""
        if n.midi is None:
            add(n, "missing_pitch", "音高未知，請補上")
        elif n.string is None or n.fret is None:
            add(n, "missing_fingering", n.remark or "尚未排指法")
        if n.fret is not None and n.fret + s.capo > s.max_fret:
            add(n, "conflict", f"第 {n.fret} 格加 Capo {s.capo} 超出最高格 {s.max_fret}{held}")
        elif not pitch_matches(n, s):
            got = s.open_midi(n.string) + n.fret  # type: ignore[arg-type,operator]
            add(n, "conflict", f"第 {n.string} 弦 {n.fret} 格目前是 MIDI {got}，與音高 {n.midi} 不符{held}")
        elif n.technique in PITCH_EXEMPT:
            add(n, "check", "推弦、泛音或悶音，請人工核對音高")
        elif n.review:
            add(n, "review", n.remark or "待確認")

    fingered = [n for n in notes if n.string is not None and n.fret is not None]
    for group in _groups(fingered):
        seen: dict[int, Note] = {}
        for n in group:
            if n.string in seen:
                add(n, "conflict", f"第 {n.string} 弦同時有兩個音")
            else:
                seen[n.string] = n  # type: ignore[index]
        if not _playable([(n.string, n.fret) for n in seen.values()], max(s.max_span, 4)):  # type: ignore[misc]
            add(group[0], "conflict", "這組音的左手跨度過大，可能彈不到")
    issues.sort(key=lambda i: i["start_ms"])
    return issues
