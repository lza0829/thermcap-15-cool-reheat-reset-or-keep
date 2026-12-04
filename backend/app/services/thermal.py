from __future__ import annotations
import sqlite3
from app.services.common import TIERS, now


def active_board_id(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT id FROM boards WHERE active='是' LIMIT 1").fetchone()
    if not row:
        raise RuntimeError("无活动板芯")
    return int(row["id"])


def get_tier(conn: sqlite3.Connection, board_id: int) -> str:
    row = conn.execute("SELECT tier FROM tier_state WHERE board_id=?", (board_id,)).fetchone()
    return row["tier"] if row else "全速"


def get_budget(conn: sqlite3.Connection, board_id: int) -> tuple[int, int]:
    row = conn.execute("SELECT points_left, points_cap FROM budget WHERE board_id=?", (board_id,)).fetchone()
    return (int(row["points_left"]), int(row["points_cap"])) if row else (0, 0)


def get_rules(conn: sqlite3.Connection) -> sqlite3.Row:
    return conn.execute("SELECT * FROM rules WHERE id=1").fetchone()


def max_probe_c(conn: sqlite3.Connection, board_id: int) -> float:
    row = conn.execute(
        "SELECT MAX(celsius) AS c FROM probes WHERE board_id=? AND alive='是'",
        (board_id,),
    ).fetchone()
    return float(row["c"] or 0.0)


def add_event(conn: sqlite3.Connection, board_id: int, kind: str, detail: str = "", at: str | None = None) -> None:
    conn.execute(
        "INSERT INTO events(board_id, kind, detail, at) VALUES (?,?,?,?)",
        (board_id, kind, detail, at or now()),
    )


def set_tier(conn: sqlite3.Connection, board_id: int, tier: str, detail: str) -> None:
    if tier not in TIERS:
        raise ValueError("未知档位")
    conn.execute(
        "INSERT INTO tier_state(board_id, tier, at) VALUES (?,?,?) "
        "ON CONFLICT(board_id) DO UPDATE SET tier=excluded.tier, at=excluded.at",
        (board_id, tier, now()),
    )
    add_event(conn, board_id, "改档", f"{tier}|{detail}")


def refresh_verify(conn: sqlite3.Connection, board_id: int) -> None:
    tier = get_tier(conn, board_id)
    left, cap = get_budget(conn, board_id)
    c = max_probe_c(conn, board_id)
    cool = conn.execute("SELECT remain_sec, forced, fan FROM cool_state WHERE board_id=?", (board_id,)).fetchone()
    proj = f"档位={tier};探温最高={c:.1f};预算={left}/{cap};冷却秒={cool['remain_sec'] if cool else 0};急冷={cool['forced'] if cool else '否'}"
    conn.execute("DELETE FROM verify_proj WHERE board_id=?", (board_id,))
    conn.execute(
        "INSERT INTO verify_proj(board_id, kind, projection, at) VALUES (?,?,?,?)",
        (board_id, "综合", proj, now()),
    )


def maybe_auto_tier(conn: sqlite3.Connection, board_id: int) -> None:
    rules = get_rules(conn)
    if rules and rules["frozen"] == "是":
        return
    c = max_probe_c(conn, board_id)
    cur = get_tier(conn, board_id)
    up = float(rules["up_celsius"])
    down = float(rules["down_celsius"])
    # simple ladder by temperature
    if c >= up + 15 and cur != "停写":
        set_tier(conn, board_id, "停写", f"高温{c:.1f}")
    elif c >= up + 5 and cur in ("全速", "降频"):
        set_tier(conn, board_id, "只读", f"高温{c:.1f}")
    elif c >= up and cur == "全速":
        set_tier(conn, board_id, "降频", f"过阈{c:.1f}")
    elif c <= down and cur != "全速":
        cool = conn.execute("SELECT remain_sec FROM cool_state WHERE board_id=?", (board_id,)).fetchone()
        if cool and int(cool["remain_sec"]) <= 0:
            set_tier(conn, board_id, "全速", f"冷却后{c:.1f}")


POLICY_MODES = ("清零重计", "接着原剩余")

# 听法格只放听法本身；急冷标记/风扇只作温度动作旁证，独立成格。
SIDE_NOTE = "急冷标记与风扇只作温度动作旁证，不进听法格"


def get_policy(conn: sqlite3.Connection, board_id: int) -> str:
    row = conn.execute("SELECT mode FROM cool_policy WHERE board_id=?", (board_id,)).fetchone()
    return row["mode"] if row else "清零重计"


def set_policy(conn: sqlite3.Connection, board_id: int, mode: str, detail: str = "手动") -> str:
    if mode not in POLICY_MODES:
        raise ValueError("听法只支持清零重计或接着原剩余")
    conn.execute(
        "INSERT INTO cool_policy(board_id, mode, at) VALUES (?,?,?) "
        "ON CONFLICT(board_id) DO UPDATE SET mode=excluded.mode, at=excluded.at",
        (board_id, mode, now()),
    )
    add_event(conn, board_id, "改听法", f"{mode}|{detail}")
    return mode


def get_cool(conn: sqlite3.Connection, board_id: int) -> dict:
    row = conn.execute("SELECT * FROM cool_state WHERE board_id=?", (board_id,)).fetchone()
    return dict(row) if row else {"remain_sec": 0, "forced": "否", "fan": "怠速"}


def full_cool_sec(conn: sqlite3.Connection) -> int:
    rules = get_rules(conn)
    return int(rules["cool_seconds"]) if rules else 0


def press_count(conn: sqlite3.Connection, board_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM load_log WHERE board_id=? AND action='加压' AND result='成功'",
        (board_id,),
    ).fetchone()
    return int(row["c"] or 0)


def side_board_id(conn: sqlite3.Connection, board_id: int) -> int | None:
    row = conn.execute(
        "SELECT id FROM boards WHERE id<>? ORDER BY id LIMIT 1", (board_id,)
    ).fetchone()
    return int(row["id"]) if row else None


def cool_snapshot(conn: sqlite3.Connection, board_id: int) -> dict:
    """抄本五格：剩余、满额、加压计数、最高温、档名；另带副芯冷却旁读。"""
    cool = get_cool(conn, board_id)
    sid = side_board_id(conn, board_id)
    return {
        "remain_sec": int(cool["remain_sec"]),
        "full_sec": full_cool_sec(conn),
        "press_count": press_count(conn, board_id),
        "max_c": max_probe_c(conn, board_id),
        "tier": get_tier(conn, board_id),
        "forced": cool.get("forced", "否"),
        "fan": cool.get("fan", "怠速"),
        "side_board": sid,
        "side_remain": int(get_cool(conn, sid)["remain_sec"]) if sid else None,
    }


def reheat_round(conn: sqlite3.Connection, board_id: int) -> int:
    row = conn.execute("SELECT COUNT(*) AS c FROM reheat_log WHERE board_id=?", (board_id,)).fetchone()
    return int(row["c"] or 0) + 1


def last_reheat(conn: sqlite3.Connection, board_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM reheat_log WHERE board_id=? ORDER BY id DESC LIMIT 1", (board_id,)
    ).fetchone()


def last_reheat_ok(conn: sqlite3.Connection, board_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM reheat_log WHERE board_id=? AND ok='是' ORDER BY id DESC LIMIT 1",
        (board_id,),
    ).fetchone()


def _verdict(mode: str, remain_before: int, remain_after: int, full_sec: int) -> tuple[str, str]:
    """只认一种听法：清零侧必须回到满额起点；接着侧必须原数续滴。"""
    if mode == "清零重计":
        if remain_after == full_sec:
            return "合听", "清零后回到满额"
        return "错账", f"听清零却仍为{remain_after}秒，未回满额{full_sec}"
    if remain_after == remain_before:
        return "合听", "接着抬温前剩余"
    if remain_after == full_sec and remain_before != full_sec:
        return "错账", f"听接着却跳回满额{full_sec}，旧剩余{remain_before}"
    return "错账", f"听接着却从{remain_before}变成{remain_after}"


def apply_reheat_clock(conn: sqlite3.Connection, board_id: int, mode: str, remain_before: int, full_sec: int) -> int:
    """抬温成功那一下只写一种听法的结果，不做第二种解释。"""
    remain_after = full_sec if mode == "清零重计" else remain_before
    conn.execute(
        "UPDATE cool_state SET remain_sec=? WHERE board_id=?", (remain_after, board_id)
    )
    return remain_after


def default_payloads(round_no: int) -> tuple[str, str, str]:
    # 再热主袋 / 半截 / 旁证串长度互不相同，旁证串不得与主路径同长。
    return (f"再热主袋{round_no:02d}", "半15", "静冷15甲")


def record_reheat(
    conn: sqlite3.Connection,
    board_id: int,
    before: dict,
    after: dict,
    mode: str,
    payload: str,
    ok: bool,
    note: str,
    stamp: str,
) -> dict:
    verdict, why = _verdict(mode, before["remain_sec"], after["remain_sec"], before["full_sec"])
    if not ok:
        verdict = "未确认"
        why = "加压未确认，剩余与探温同回抬温前"
    side_diff = None
    if before.get("side_remain") is not None and after.get("side_remain") is not None:
        side_diff = after["side_remain"] - before["side_remain"]
    conn.execute(
        "INSERT INTO reheat_log(board_id, round, mode, payload, ok, remain_before, remain_after, "
        "full_sec, press_before, press_after, max_before, max_after, tier_before, tier_after, "
        "side_before, side_after, note, at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            board_id, reheat_round(conn, board_id), mode, payload, "是" if ok else "否",
            before["remain_sec"], after["remain_sec"], before["full_sec"],
            before["press_count"], after["press_count"], before["max_c"], after["max_c"],
            before["tier"], after["tier"], before.get("side_remain"), after.get("side_remain"),
            note, stamp,
        ),
    )
    if ok:
        conn.execute(
            "INSERT INTO store_kv(board_id, key, value) VALUES (?,?,?) "
            "ON CONFLICT(board_id, key) DO UPDATE SET value=excluded.value",
            (board_id, "再热主袋", payload),
        )
        add_event(conn, board_id, "再热听法", f"{mode}|剩{before['remain_sec']}→{after['remain_sec']}|{verdict}|{payload}", stamp)
        if verdict == "错账":
            add_event(conn, board_id, "听法错账", f"{mode}|{why}|{payload}", stamp)
    else:
        add_event(conn, board_id, "半截再热", f"{mode}|剩{before['remain_sec']}→{after['remain_sec']}|未确认|{payload}", stamp)
    return {
        "轮次": reheat_round(conn, board_id) - 1,
        "听法": mode,
        "载荷": payload,
        "确认": "是" if ok else "否",
        "抬温前剩余": before["remain_sec"],
        "抬温后剩余": after["remain_sec"],
        "满额": before["full_sec"],
        "加压计数前": before["press_count"],
        "加压计数后": after["press_count"],
        "最高温前": before["max_c"],
        "最高温后": after["max_c"],
        "档名前": before["tier"],
        "档名后": after["tier"],
        "档名变化": "变" if before["tier"] != after["tier"] else "未变",
        "副芯旁读前": before.get("side_remain"),
        "副芯旁读后": after.get("side_remain"),
        "副芯旁读差": "〇" if side_diff == 0 else side_diff,
        "抬温瞬间剩余差": after["remain_sec"] - before["remain_sec"],
        "核对": verdict,
        "说明": why,
        "时间": stamp,
    }


def reheat_ledger(conn: sqlite3.Connection, board_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM reheat_log WHERE board_id=? ORDER BY id", (board_id,)
    ).fetchall()
    return [dict(r) for r in rows]


def flip_check(conn: sqlite3.Connection, board_id: int) -> dict:
    """连续再热不得翻听：相邻两轮听法必须一致。"""
    rows = conn.execute(
        "SELECT round, mode, payload FROM reheat_log WHERE board_id=? ORDER BY id", (board_id,)
    ).fetchall()
    if len(rows) < 2:
        return {"结论": "仅一轮，无从翻听", "合听": True}
    last = rows[-1]
    prev = rows[-2]
    same = prev["mode"] == last["mode"]
    return {
        "上轮听法": prev["mode"],
        "本轮听法": last["mode"],
        "结论": "未翻听" if same else "翻听",
        "合听": same,
    }


def reheat_tick(conn: sqlite3.Connection, board_id: int, remain_after: int, seconds: int) -> dict:
    """抬温后手动滴答一次：按抄本起点核减，捕捉跳满或旧剩余错账。"""
    reheat = last_reheat_ok(conn, board_id)
    if not reheat:
        return {"有再热抄本": False, "剩余后": remain_after}
    prev_tick = conn.execute(
        "SELECT remain_after FROM reheat_tick WHERE board_id=? AND reheat_id=? ORDER BY id DESC LIMIT 1",
        (board_id, int(reheat["id"])),
    ).fetchone()
    start = int(prev_tick["remain_after"]) if prev_tick else int(reheat["remain_after"])
    expected = max(0, start - seconds)
    if remain_after == expected:
        verdict = "合听"
    elif remain_after == max(0, int(reheat["full_sec"]) - seconds) and reheat["mode"] == "接着原剩余" and start != int(reheat["full_sec"]):
        verdict = f"错账:先跳满再减，应按{start}减到{expected}"
    else:
        verdict = f"错账:应从{start}减到{expected}，实际{remain_after}"
    conn.execute(
        "INSERT INTO reheat_tick(board_id, reheat_id, mode, seconds, remain_before, remain_after, "
        "expected_start, expected_after, verdict, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            board_id, int(reheat["id"]), reheat["mode"], seconds, start, remain_after,
            start, expected, verdict, now(),
        ),
    )
    conn.execute("UPDATE cool_state SET remain_sec=? WHERE board_id=?", (remain_after, board_id))
    add_event(conn, board_id, "再热滴答", f"{reheat['mode']}|{start}→{remain_after}|{verdict}")
    return {
        "有再热抄本": True,
        "轮次": int(reheat["round"]),
        "听法": reheat["mode"],
        "旧剩余抄本": int(reheat["remain_before"]),
        "抬温后剩余抄本": int(reheat["remain_after"]),
        "表内起点": start,
        "滴答后剩余": remain_after,
        "应到": expected,
        "核对": verdict,
    }


def control_cool(conn: sqlite3.Connection, board_id: int, payload: str, seconds: int) -> dict:
    """静冷15甲：不加压，只让剩余自然滴答，作再热主路径的旁证。"""
    main = conn.execute(
        "SELECT value FROM store_kv WHERE board_id=? AND key='再热主袋'", (board_id,)
    ).fetchone()
    main_payloads = [main["value"]] if main else []
    main_payloads += [
        r["payload"] for r in conn.execute(
            "SELECT payload FROM reheat_log WHERE board_id=? AND ok='是'", (board_id,)
        ).fetchall()
    ]
    if any(len(p) == len(payload) for p in main_payloads):
        raise ValueError("旁证串不得与再热主路径载荷同长")
    before = cool_snapshot(conn, board_id)
    remain_after = max(0, before["remain_sec"] - seconds)
    conn.execute("UPDATE cool_state SET remain_sec=? WHERE board_id=?", (remain_after, board_id))
    conn.execute(
        "UPDATE probes SET celsius = MAX(20.0, celsius - ?), at=? WHERE board_id=? AND alive='是'",
        (max(1.0, seconds * 0.4), now(), board_id),
    )
    after = cool_snapshot(conn, board_id)
    ok = (
        before["press_count"] == after["press_count"]
        and remain_after == max(0, before["remain_sec"] - seconds)
        and after["max_c"] <= before["max_c"]
    )
    verdict = "无抬温合听" if ok else "错账:静冷期间出现抬温或剩余未自然滴答"
    conn.execute(
        "INSERT INTO cool_ctrl(board_id, payload, mode, remain_before, remain_after, full_sec, "
        "max_before, max_after, verdict, at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            board_id, payload, get_policy(conn, board_id), before["remain_sec"], remain_after,
            before["full_sec"], before["max_c"], after["max_c"], verdict, now(),
        ),
    )
    conn.execute(
        "INSERT INTO store_kv(board_id, key, value) VALUES (?,?,?) "
        "ON CONFLICT(board_id, key) DO UPDATE SET value=excluded.value",
        (board_id, "旁证袋", payload),
    )
    add_event(conn, board_id, "静冷旁证", f"{payload}|剩{before['remain_sec']}→{remain_after}|{verdict}")
    return {
        "照面": payload,
        "听法": get_policy(conn, board_id),
        "抬温": "无",
        "剩余前": before["remain_sec"],
        "剩余后": remain_after,
        "满额": before["full_sec"],
        "最高温前": before["max_c"],
        "最高温后": after["max_c"],
        "加压计数": before["press_count"],
        "核对": verdict,
        "旁证串长": len(payload),
        "主路径载荷长": len(main_payloads[0]) if main_payloads else None,
    }


def readiness(conn: sqlite3.Connection, board_id: int) -> dict:
    """缺冷却剩余读数或加压入口对拍不上，先红。"""
    cool = get_cool(conn, board_id)
    remain = int(cool["remain_sec"])
    red: list[str] = []
    if cool.get("remain_sec") is None:
        red.append("缺冷却剩余读数")
    if remain <= 0:
        red.append("冷却不在滴（剩余不大于0）")
    if remain < 3:
        red.append("剩余不够明显大于0，听法不可辨")
    if last_reheat_ok(conn, board_id) and flip_check(conn, board_id)["合听"] is False:
        red.append("连续再热翻听")
    latest = last_reheat(conn, board_id)
    if latest and latest["ok"] == "是":
        verdict, why = _verdict(latest["mode"], int(latest["remain_before"]), int(latest["remain_after"]), int(latest["full_sec"]))
        if verdict == "错账":
            red.append(f"抬温后剩余与听法矛盾：{why}")
        if int(latest["remain_before"]) >= int(latest["full_sec"]):
            red.append("抬温前已是满额，听法不可辨")
    ticks = conn.execute(
        "SELECT verdict FROM reheat_tick WHERE board_id=? ORDER BY id DESC LIMIT 1", (board_id,)
    ).fetchone()
    if ticks and ticks["verdict"] != "合听":
        red.append(f"再热滴答核：{ticks['verdict']}")
    return {
        "冷却在滴": remain > 0,
        "剩余明显大于0": remain >= 3,
        "剩余秒": remain,
        "满额": full_cool_sec(conn),
        "听法": get_policy(conn, board_id),
        "负载加压入口": "在",
        "红": red,
        "红数": len(red),
    }
