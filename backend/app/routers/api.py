from __future__ import annotations
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from app.db import db
from app.services.common import now, row_dict
from app.services import thermal as th

router = APIRouter()


class WriteIn(BaseModel):
    payload: str = Field(min_length=1, max_length=64)


class LoadIn(BaseModel):
    delta_c: float = 8.0
    confirm: bool = True
    payload: str | None = Field(default=None, max_length=64)


class PolicyIn(BaseModel):
    mode: str


class HalfReheatIn(BaseModel):
    payload: str = Field(default="半15", min_length=1, max_length=64)


class ControlIn(BaseModel):
    payload: str = Field(default="静冷15甲", min_length=1, max_length=64)
    seconds: int = 15


class CoolTickIn(BaseModel):
    seconds: int = 5


class RulesIn(BaseModel):
    up_celsius: float | None = None
    down_celsius: float | None = None
    cool_seconds: int | None = None
    write_cost: int | None = None
    frozen: str | None = None


class TierIn(BaseModel):
    tier: str


class BoardIn(BaseModel):
    board_id: int


class InflightIn(BaseModel):
    payload: str = Field(min_length=1, max_length=64)


class InflightFinishIn(BaseModel):
    id: int
    success: bool = True


@router.get("/探温")
def list_probes():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM probes WHERE board_id=? ORDER BY id", (bid,)
        ).fetchall()
        return {"板芯": bid, "探头": [row_dict(r) for r in rows], "最高": th.max_probe_c(conn, bid)}


@router.get("/档位")
def get_tier():
    with db() as conn:
        bid = th.active_board_id(conn)
        return {"板芯": bid, "档位": th.get_tier(conn, bid)}


@router.post("/档位/手动")
def set_tier_manual(body: TierIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        rules = th.get_rules(conn)
        if rules and rules["frozen"] == "是":
            raise HTTPException(400, "温规已冻结，拒手动改档")
        th.set_tier(conn, bid, body.tier, "手动")
        th.refresh_verify(conn, bid)
        return {"板芯": bid, "档位": body.tier}


@router.get("/许写")
def list_writes():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM write_log WHERE board_id=? ORDER BY id DESC LIMIT 30", (bid,)
        ).fetchall()
        kv = conn.execute(
            "SELECT key, value FROM store_kv WHERE board_id=?", (bid,)
        ).fetchall()
        return {"板芯": bid, "回执": [row_dict(r) for r in rows], "落点": [row_dict(r) for r in kv]}


@router.post("/许写")
def do_write(body: WriteIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        tier = th.get_tier(conn, bid)
        left, _cap = th.get_budget(conn, bid)
        rules = th.get_rules(conn)
        cost = int(rules["write_cost"]) if rules else 5
        result = "成功"
        if tier == "停写":
            result = "失败:停写档"
        elif tier == "只读":
            result = "失败:只读档拒写"
        elif left < cost:
            result = "失败:预算不足"
        else:
            left2 = left - cost
            conn.execute(
                "UPDATE budget SET points_left=? WHERE board_id=?", (left2, bid)
            )
            conn.execute(
                "INSERT INTO store_kv(board_id, key, value) VALUES (?,?,?) "
                "ON CONFLICT(board_id, key) DO UPDATE SET value=excluded.value",
                (bid, "样本", body.payload),
            )
            left = left2
        conn.execute(
            "INSERT INTO write_log(board_id, payload, result, tier_seen, budget_after, at) "
            "VALUES (?,?,?,?,?,?)",
            (bid, body.payload, result, tier, left if result.startswith("成功") else left, now()),
        )
        th.add_event(conn, bid, "许写", f"{result}|{body.payload}")
        th.refresh_verify(conn, bid)
        return {"结果": result, "档位": tier, "预算余": left}


@router.get("/负载")
def list_load():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM load_log WHERE board_id=? ORDER BY id DESC LIMIT 30", (bid,)
        ).fetchall()
        return {"板芯": bid, "记录": [row_dict(r) for r in rows]}


@router.post("/负载/加压")
def load_up(body: LoadIn):
    """再热入口：抬温成功只按一种听法结算冷却秒；失败则剩余与探温同回抬温前。"""
    with db() as conn:
        bid = th.active_board_id(conn)
        delta = float(body.delta_c)
        mode = th.get_policy(conn, bid)
        stamp = now()
        before = th.cool_snapshot(conn, bid)
        payload = body.payload or th.default_payloads(th.reheat_round(conn, bid))[0]
        if not body.confirm:
            # 半截水位：加压未确认，不改剩余、不改探温
            conn.execute(
                "INSERT INTO load_log(board_id, action, delta_c, result, at) VALUES (?,?,?,?,?)",
                (bid, "加压", delta, "未确认", stamp),
            )
            th.add_event(conn, bid, "半截再热", f"{mode}|未确认|{payload}", stamp)
            after = th.cool_snapshot(conn, bid)
            th.record_reheat(
                conn, bid, before, after, mode, payload, ok=False,
                note="加压未确认，剩余与探温同回抬温前", stamp=stamp,
            )
            th.refresh_verify(conn, bid)
            return {"结果": "未确认", "抬温": "未确认", "听法": mode, "冷却": after, "改档": "无"}
        conn.execute(
            "UPDATE probes SET celsius = celsius + ?, at=? WHERE board_id=? AND alive='是'",
            (delta, stamp, bid),
        )
        conn.execute(
            "INSERT INTO load_log(board_id, action, delta_c, result, at) VALUES (?,?,?,?,?)",
            (bid, "加压", delta, "成功", stamp),
        )
        th.add_event(conn, bid, "加压", f"+{delta}", stamp)
        th.maybe_auto_tier(conn, bid)
        remain_after = th.apply_reheat_clock(conn, bid, mode, before["remain_sec"], before["full_sec"])
        after = th.cool_snapshot(conn, bid)
        th.record_reheat(
            conn, bid, before, after, mode, payload, ok=True,
            note="抬温成功", stamp=stamp,
        )
        th.refresh_verify(conn, bid)
        return {
            "结果": "成功",
            "听法": mode,
            "抬温前剩余": before["remain_sec"],
            "抬温后剩余": remain_after,
            "满额": before["full_sec"],
            "最高": after["max_c"],
            "档位": after["tier"],
            "加压计数": after["press_count"],
        }


@router.get("/加压计数")
def get_press_count():
    with db() as conn:
        bid = th.active_board_id(conn)
        return {"板芯": bid, "加压计数": th.press_count(conn, bid)}


@router.post("/负载/卸压")
def load_down(body: LoadIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        delta = abs(float(body.delta_c))
        conn.execute(
            "UPDATE probes SET celsius = MAX(20.0, celsius - ?), at=? WHERE board_id=? AND alive='是'",
            (delta, now(), bid),
        )
        conn.execute(
            "INSERT INTO load_log(board_id, action, delta_c, result, at) VALUES (?,?,?,?,?)",
            (bid, "卸压", -delta, "成功", now()),
        )
        th.add_event(conn, bid, "卸压", f"-{delta}")
        th.maybe_auto_tier(conn, bid)
        th.refresh_verify(conn, bid)
        return {"最高": th.max_probe_c(conn, bid), "档位": th.get_tier(conn, bid)}


@router.get("/冷却")
def get_cool():
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT * FROM cool_state WHERE board_id=?", (bid,)).fetchone()
        return {"板芯": bid, "冷却": row_dict(row)}


@router.post("/冷却/滴答")
def cool_tick(body: CoolTickIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT remain_sec FROM cool_state WHERE board_id=?", (bid,)).fetchone()
        before = int(row["remain_sec"])
        remain = max(0, before - max(0, int(body.seconds)))
        conn.execute("UPDATE cool_state SET remain_sec=? WHERE board_id=?", (remain, bid))
        # also gently cool temperature
        conn.execute(
            "UPDATE probes SET celsius = MAX(20.0, celsius - ?), at=? WHERE board_id=? AND alive='是'",
            (max(1.0, body.seconds * 0.4), now(), bid),
        )
        th.maybe_auto_tier(conn, bid)
        # 若本轮已抬温，按再热抄本起点核减（抓跳满或旧剩余错账）
        audit = th.reheat_tick(conn, bid, remain, max(0, int(body.seconds)))
        th.add_event(conn, bid, "冷却滴答", f"剩余{remain}")
        th.refresh_verify(conn, bid)
        return {"剩余秒": remain, "档位": th.get_tier(conn, bid), "最高": th.max_probe_c(conn, bid), "再热核": audit}


@router.get("/听法")
def get_policy():
    with db() as conn:
        bid = th.active_board_id(conn)
        return {
            "板芯": bid,
            "听法": th.get_policy(conn, bid),
            "可选": list(th.POLICY_MODES),
            "满额": th.full_cool_sec(conn),
            "剩余秒": th.get_cool(conn, bid)["remain_sec"],
            "旁注": th.SIDE_NOTE,
        }


@router.post("/听法")
def set_policy(body: PolicyIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        try:
            mode = th.set_policy(conn, bid, body.mode)
        except ValueError as e:
            raise HTTPException(400, str(e))
        th.refresh_verify(conn, bid)
        return {"板芯": bid, "听法": mode}


@router.post("/负载/半截")
def half_reheat(body: HalfReheatIn):
    """半截水位再热：加压未确认，剩余与探温必须同回抬温前。"""
    with db() as conn:
        bid = th.active_board_id(conn)
        mode = th.get_policy(conn, bid)
        stamp = now()
        before = th.cool_snapshot(conn, bid)
        conn.execute(
            "INSERT INTO load_log(board_id, action, delta_c, result, at) VALUES (?,?,?,?,?)",
            (bid, "加压", 0.0, "未确认", stamp),
        )
        th.add_event(conn, bid, "半截再热", f"{mode}|未确认|{body.payload}", stamp)
        after = th.cool_snapshot(conn, bid)
        rec = th.record_reheat(
            conn, bid, before, after, mode, body.payload, ok=False,
            note="加压未确认，剩余与探温同回抬温前", stamp=stamp,
        )
        th.refresh_verify(conn, bid)
        return {"结果": "未确认", "抬温": "未确认", "冷却": after, "抄本": rec}


@router.post("/冷却/对照")
def control_run(body: ControlIn):
    """静冷15甲：不加压，只让剩余自然滴答，作再热主路径旁证。"""
    with db() as conn:
        bid = th.active_board_id(conn)
        try:
            out = th.control_cool(conn, bid, body.payload, max(0, int(body.seconds)))
        except ValueError as e:
            raise HTTPException(400, str(e))
        th.refresh_verify(conn, bid)
        return out


@router.get("/再热抄本")
def get_reheat_ledger():
    with db() as conn:
        bid = th.active_board_id(conn)
        return {
            "板芯": bid,
            "抄本": th.reheat_ledger(conn, bid),
            "翻听核": th.flip_check(conn, bid),
            "上一轮": row_dict(th.last_reheat(conn, bid)),
            "就绪": th.readiness(conn, bid),
        }


@router.get("/同屏")
def same_screen():
    """冷却、负载、探温、档位、烫迹、烫核旁读放同一屏；听法格只放听法。"""
    with db() as conn:
        bid = th.active_board_id(conn)
        th.refresh_verify(conn, bid)
        cool = th.cool_snapshot(conn, bid)
        ledger = th.reheat_ledger(conn, bid)
        latest = ledger[-1] if ledger else None
        events = conn.execute(
            "SELECT * FROM events WHERE board_id=? ORDER BY id DESC LIMIT 20", (bid,)
        ).fetchall()
        proj = conn.execute(
            "SELECT * FROM verify_proj WHERE board_id=? ORDER BY id DESC LIMIT 1", (bid,)
        ).fetchall()
        return {
            "板芯": bid,
            "听法": th.get_policy(conn, bid),
            "听法旁注": th.SIDE_NOTE,
            "冷却": cool,
            "负载": [
                row_dict(r) for r in conn.execute(
                    "SELECT * FROM load_log WHERE board_id=? ORDER BY id DESC LIMIT 10", (bid,)
                ).fetchall()
            ],
            "探温": {
                "最高": cool["max_c"],
                "探头": [
                    dict(r) for r in conn.execute(
                        "SELECT * FROM probes WHERE board_id=? ORDER BY id", (bid,)
                    ).fetchall()
                ],
            },
            "档位": cool["tier"],
            "烫迹": [dict(r) for r in events],
            "烫核旁读": [dict(r) for r in proj],
            "抄本": ledger,
            "翻听核": th.flip_check(conn, bid),
            "就绪": th.readiness(conn, bid),
            "温度动作旁证": {"急冷标记": cool.get("forced"), "风扇": cool.get("fan")},
            "上一轮抬温瞬间剩余差": latest["remain_after"] - latest["remain_before"] if latest else None,
        }


@router.get("/预算")
def get_budget():
    with db() as conn:
        bid = th.active_board_id(conn)
        left, cap = th.get_budget(conn, bid)
        return {"板芯": bid, "余量": left, "上限": cap}


@router.post("/预算/重置")
def reset_budget():
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT points_cap FROM budget WHERE board_id=?", (bid,)).fetchone()
        cap = int(row["points_cap"])
        conn.execute("UPDATE budget SET points_left=? WHERE board_id=?", (cap, bid))
        th.add_event(conn, bid, "预算重置", str(cap))
        th.refresh_verify(conn, bid)
        return {"余量": cap, "上限": cap}


@router.get("/板芯")
def list_boards():
    with db() as conn:
        rows = conn.execute("SELECT * FROM boards ORDER BY id").fetchall()
        return {"板芯": [row_dict(r) for r in rows]}


@router.post("/板芯/切换")
def switch_board(body: BoardIn):
    with db() as conn:
        exists = conn.execute("SELECT id FROM boards WHERE id=?", (body.board_id,)).fetchone()
        if not exists:
            raise HTTPException(404, "板芯不存在")
        conn.execute("UPDATE boards SET active='否'")
        conn.execute("UPDATE boards SET active='是' WHERE id=?", (body.board_id,))
        th.add_event(conn, body.board_id, "切板芯", "")
        th.refresh_verify(conn, body.board_id)
        return {"当前": body.board_id}


@router.get("/温规")
def get_rules():
    with db() as conn:
        return {"温规": row_dict(th.get_rules(conn))}


@router.post("/温规")
def set_rules(body: RulesIn):
    with db() as conn:
        cur = th.get_rules(conn)
        if cur and cur["frozen"] == "是" and body.frozen != "否":
            # allow unfreeze
            if body.up_celsius is not None or body.down_celsius is not None or body.cool_seconds is not None or body.write_cost is not None:
                raise HTTPException(400, "冻结中拒改阈值")
        fields = []
        vals = []
        for k in ("up_celsius", "down_celsius", "cool_seconds", "write_cost", "frozen"):
            v = getattr(body, k)
            if v is not None:
                fields.append(f"{k}=?")
                vals.append(v)
        if not fields:
            raise HTTPException(400, "无改动")
        conn.execute(f"UPDATE rules SET {', '.join(fields)} WHERE id=1", vals)
        bid = th.active_board_id(conn)
        th.add_event(conn, bid, "改温规", ",".join(fields))
        th.refresh_verify(conn, bid)
        return {"温规": row_dict(th.get_rules(conn))}


@router.get("/烫迹")
def list_events():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM events WHERE board_id=? ORDER BY id DESC LIMIT 50", (bid,)
        ).fetchall()
        return {"板芯": bid, "事件": [row_dict(r) for r in rows]}


@router.get("/半烫")
def list_inflight():
    with db() as conn:
        bid = th.active_board_id(conn)
        rows = conn.execute(
            "SELECT * FROM inflight WHERE board_id=? ORDER BY id DESC", (bid,)
        ).fetchall()
        return {"板芯": bid, "在途": [row_dict(r) for r in rows]}


@router.post("/半烫/开始")
def inflight_start(body: InflightIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        tier = th.get_tier(conn, bid)
        cur = conn.execute(
            "SELECT id FROM inflight WHERE board_id=? AND state='在途' LIMIT 1", (bid,)
        ).fetchone()
        if cur:
            raise HTTPException(400, "已有半烫在途")
        conn.execute(
            "INSERT INTO inflight(board_id, payload, state, tier_at_start, at) VALUES (?,?,?,?,?)",
            (bid, body.payload, "在途", tier, now()),
        )
        th.add_event(conn, bid, "半烫开始", body.payload)
        th.refresh_verify(conn, bid)
        row = conn.execute(
            "SELECT * FROM inflight WHERE board_id=? AND state='在途'", (bid,)
        ).fetchone()
        return row_dict(row)


@router.post("/半烫/收口")
def inflight_finish(body: InflightFinishIn):
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT * FROM inflight WHERE id=?", (body.id,)).fetchone()
        if not row or row["board_id"] != bid:
            raise HTTPException(404, "半烫行不存在")
        if row["state"] != "在途":
            raise HTTPException(400, "非在途")
        tier_now = th.get_tier(conn, bid)
        if body.success:
            # complete under current tier rules via write path semantics
            left, _ = th.get_budget(conn, bid)
            rules = th.get_rules(conn)
            cost = int(rules["write_cost"])
            if tier_now in ("只读", "停写"):
                state = "失败收口"
                detail = f"现档{tier_now}"
            elif left < cost:
                state = "失败收口"
                detail = "预算不足"
            else:
                conn.execute(
                    "UPDATE budget SET points_left=? WHERE board_id=?", (left - cost, bid)
                )
                conn.execute(
                    "INSERT INTO store_kv(board_id, key, value) VALUES (?,?,?) "
                    "ON CONFLICT(board_id, key) DO UPDATE SET value=excluded.value",
                    (bid, "样本", row["payload"]),
                )
                state = "成功收口"
                detail = f"起档{row['tier_at_start']}|现档{tier_now}"
        else:
            state = "回退"
            detail = "主动失败"
        conn.execute("UPDATE inflight SET state=? WHERE id=?", (state, body.id))
        th.add_event(conn, bid, "半烫收口", f"{state}|{detail}")
        th.refresh_verify(conn, bid)
        return {"状态": state, "说明": detail, "现档": tier_now}


@router.get("/烫核")
def get_verify():
    with db() as conn:
        bid = th.active_board_id(conn)
        th.refresh_verify(conn, bid)
        rows = conn.execute(
            "SELECT * FROM verify_proj WHERE board_id=? ORDER BY id", (bid,)
        ).fetchall()
        return {
            "板芯": bid,
            "投影": [row_dict(r) for r in rows],
            "档位": th.get_tier(conn, bid),
            "最高": th.max_probe_c(conn, bid),
            "预算": th.get_budget(conn, bid),
        }


@router.get("/急冷")
def get_force_cool():
    with db() as conn:
        bid = th.active_board_id(conn)
        row = conn.execute("SELECT * FROM cool_state WHERE board_id=?", (bid,)).fetchone()
        return {"板芯": bid, "急冷": row_dict(row)}


@router.post("/急冷")
def force_cool():
    with db() as conn:
        bid = th.active_board_id(conn)
        conn.execute(
            "UPDATE cool_state SET remain_sec=0, forced='是', fan='强风' WHERE board_id=?",
            (bid,),
        )
        conn.execute(
            "UPDATE probes SET celsius = MAX(20.0, celsius - 20.0), at=? WHERE board_id=? AND alive='是'",
            (now(), bid),
        )
        th.maybe_auto_tier(conn, bid)
        th.add_event(conn, bid, "急冷", "强风")
        th.refresh_verify(conn, bid)
        return {
            "最高": th.max_probe_c(conn, bid),
            "档位": th.get_tier(conn, bid),
            "冷却": row_dict(
                conn.execute("SELECT * FROM cool_state WHERE board_id=?", (bid,)).fetchone()
            ),
        }
