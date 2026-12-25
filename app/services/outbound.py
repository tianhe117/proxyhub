from typing import Literal

from pydantic import Field

from ..models import Model, Problem
from .views import ref


class Members(Model):
    node_ids: list[int]
    default_node_id: int | None = None


class Create(Members):
    node_ids: list[int] = []
    name: str = Field(pattern=r"\S")
    type: Literal["MANUAL", "AUTO"] = "MANUAL"


class Rename(Model):
    name: str = Field(default=None, pattern=r"\S")
    type: Literal["MANUAL", "AUTO"] = None


class Selection(Model):
    node_id: int


class Move(Selection):
    direction: Literal["up", "down"]


def configure(new, key, method, action, body):
    o = new.outs.get(key)
    if o and o["type"] == "DIRECT":
        raise Problem("DIRECT 只读", 409, "read_only")
    if not o:
        if method != "POST" or action:
            raise Problem("出站不存在", 404, "not_found")
        cfg = Create.model_validate(body)
        o = dict(id=key, type=cfg.type, name=cfg.name.strip(), node_ids=[], default_node_id=None)
        new.outs[key] = o
    elif method == "DELETE" and not body:
        refs = new.bindings(key)
        if refs:
            raise Problem(
                "请先改绑或解绑相关入站",
                409,
                "referenced",
                references=[dict(type="inbound", **ref(i)) for i in refs],
            )
        del new.outs[key]
        return
    elif method == "PATCH" and not action:
        cfg = Rename.model_validate(body)
        if cfg.name:
            o["name"] = cfg.name.strip()
        if cfg.type:
            o["type"] = cfg.type
        if not body:
            raise Problem("请指定名称或类型")
        return
    elif action == "members" and method == "PUT":
        cfg = Members.model_validate(body)
    elif action in ("selection", "move"):
        cmd = (Move if action == "move" else Selection).model_validate(body)
        ids = o["node_ids"]
        if cmd.node_id not in ids:
            raise Problem("目标不在节点池中")
        if action == "move":
            i = ids.index(cmd.node_id)
            j = i + (1 if cmd.direction == "down" else -1)
            if not 0 <= j < len(ids):
                raise Problem("已到达排序边界")
            ids[i], ids[j] = ids[j], ids[i]
        else:
            o["default_node_id"] = cmd.node_id
        return
    else:
        raise Problem("操作无效")
    ids = cfg.node_ids
    if len(set(ids)) != len(ids) or not set(ids) <= new.nodes.keys():
        raise Problem("节点重复或不存在")
    if cfg.default_node_id is not None and cfg.default_node_id not in ids:
        raise Problem("默认节点必须属于节点池")
    previous = o["node_ids"]
    pool = [k for k in previous if k in ids] + [k for k in ids if k not in previous]
    selected = cfg.default_node_id or o["default_node_id"]
    o.update(
        node_ids=pool, default_node_id=selected if selected in pool else pool[0] if pool else None
    )


def selection(old, new, key, path):
    if key not in old.outs or key not in new.outs:
        return False
    a, b = old.outs[key], new.outs[key]
    if b["type"] != "MANUAL":
        return False
    return path.endswith("/selection") or (
        path.endswith("/members")
        and a["node_ids"] == b["node_ids"]
        and a["default_node_id"] != b["default_node_id"]
    )


async def switch(h, new, key):
    inst = h.rt.live[key]
    target = new.outs[key]["default_node_id"]
    saved = h.net.outs[key]["default_node_id"]
    await h.rt.verify(target)
    before = inst.current
    try:
        ok = await inst.select(target)
    except Problem as exc:
        h.events.write(
            "switch", f"Gateway #{key} 切至节点 #{target} 失败（{exc.body['code']}）", True
        )
        if exc.body["code"] != "unknown":
            raise
        return dict(
            status="unknown",
            saved=False,
            message="切换结果未知，请刷新核实",
            current_node_id=None,
            default_node_id=saved,
        )
    inst.blocked = None
    h.rt.epoch += 1
    h.events.write(
        "switch",
        f"Gateway #{key} 已核实选择 #{before} → #{target}",
        outbound_id=key,
        node_id=target,
    )
    errors = []
    if not ok:
        errors.append(
            dict(outbound_id=key, code="cleanup_failed", message="已切换，旧连接清理失败")
        )
    try:
        new.commit(h.db, h.net)
    except Exception:
        errors.append(
            dict(
                outbound_id=key,
                code="save_failed",
                message=f"当前 #{target}，保存失败，原默认 #{saved}",
            )
        )
        h.events.write("switch", f"Gateway #{key} 保存默认节点失败", True)
        success = False
    else:
        h.net = new
        h.revision += 1
        saved = target
        success = True
    return dict(
        status="partial" if errors else "success",
        errors=errors,
        current_node_id=target,
        default_node_id=saved,
        saved=success,
        revision=h.revision,
    )
