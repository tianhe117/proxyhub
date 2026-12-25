import re
from uuid import UUID

from ..models import Problem

CIPHERS = {
    "aes-256-gcm",
    "aes-128-gcm",
    "aes-192-gcm",
    "chacha20-ietf-poly1305",
    "xchacha20-ietf-poly1305",
}


def validate_options(proto, value, old):
    options = {}
    data = value.copy()
    if proto in ("mixed", "socks5", "shadowsocks"):
        options["udp"] = data.pop("udp", old.get("udp", False))
        if type(options["udp"]) is not bool:
            raise Problem("UDP 开关无效")
    if proto in ("http", "socks5", "mixed"):
        auth = data.pop("auth", "keep" if "username" in old else "none")
        if auth == "keep" and "username" in old:
            options.update(username=old["username"], password=old["password"])
        elif auth == "set":
            for field in ("username", "password"):
                s = data.pop(field, None)
                if not isinstance(s, str) or not s.strip() or len(s.encode()) > 255:
                    raise Problem("请填写有效的用户名和密码")
                options[field] = s
        elif auth != "none":
            raise Problem("认证方式无效")
    elif proto == "shadowsocks":
        cipher = data.pop("cipher", old.get("cipher", "aes-256-gcm"))
        pw = data.pop("password", "")
        if pw == "":
            pw = old.get("password")
        if (
            not isinstance(cipher, str)
            or cipher not in CIPHERS
            or not isinstance(pw, str)
            or not pw
        ):
            raise Problem("请检查加密方式和密码")
        options.update(cipher=cipher, password=pw)
    elif proto == "vmess":
        uid = data.pop("uuid", "")
        if uid == "":
            uid = old.get("uuid")
        if not isinstance(uid, str) or not re.fullmatch(
            r"[\da-fA-F]{8}(?:-[\da-fA-F]{4}){3}-[\da-fA-F]{12}", uid
        ):
            raise Problem("UUID 格式错误")
        aid = data.pop("alter_id", old.get("alter_id", 0))
        network = data.pop("network", old.get("network", "tcp"))
        if (
            not isinstance(aid, int)
            or isinstance(aid, bool)
            or aid < 0
            or network not in ("tcp", "ws")
        ):
            raise Problem("请检查 alterId 和传输方式")
        options.update(uuid=str(UUID(uid)), alter_id=aid, network=network)
        if network == "ws":
            path = data.pop("ws_path", old.get("ws_path", "/"))
            if not isinstance(path, str) or not re.fullmatch(r"/\S*", path):
                raise Problem("WS Path 必须以 / 开头且不含空白字符")
            options["ws_path"] = path
    else:
        raise Problem("协议无效")
    if data:
        raise Problem("存在当前协议不支持的字段")
    return options


def inbound(h, net, key, body):
    old = net.ins.get(key, {})
    data = body.model_dump(exclude_unset=True)
    proto = data.get("protocol", old.get("protocol", "mixed"))
    name = data.get("name", old.get("name"))
    port = data.get("port", old.get("port"))
    if not name or not name.strip() or not port or data.get("options", {}) is None:
        raise Problem("请输入名称和有效端口")
    if port == h.config.web.port:
        raise Problem("端口与 Web 服务冲突", 409, "web_port")
    for i in net.ins.values():
        if i["id"] != key and i["port"] == port:
            raise Problem(f"端口已被其他入站 #{i['id']} 使用", 409, "duplicate_port")
    opts = validate_options(
        proto, data.get("options", {}), old["options"] if old.get("protocol") == proto else {}
    )
    net.ins[key] = dict(
        id=key,
        name=name.strip(),
        port=port,
        protocol=proto,
        options=opts,
        outbound_id=old.get("outbound_id"),
    )
