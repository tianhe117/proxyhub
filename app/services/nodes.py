import json
import re

import yaml

from ..config import UniqueLoader
from ..models import Problem

# Only independent outbound adapters may be passed to the Provider.
DEPENDENCIES = {
    "dialerproxy",
    "proxyprovider",
    "proxies",
    "proxygroups",
    "provider",
    "providers",
    "proxy",
    "command",
    "cmd",
    "exec",
    "script",
    "external",
    "file",
    "configfile",
    "certificate",
    "privatekeyfile",
    "privatekeypath",
    "clientkeypath",
    "clientcertificatepath",
    "knownhosts",
    "cafile",
    "clientcertificate",
    "clientkey",
    "ca",
    "capath",
    "cert",
    "keyfile",
    "obfscommand",
    "pluginpath",
    "preup",
    "postup",
}
LOCAL_TYPES = {
    "direct",
    "reject",
    "reject-drop",
    "dns",
    "select",
    "url-test",
    "fallback",
    "load-balance",
    "relay",
    "pass",
    "compatible",
    "global",
    "block",
    "bypass",
}


def independent(obj):
    if isinstance(obj, list):
        for child in obj:
            independent(child)
    if isinstance(obj, dict):
        for k, child in obj.items():
            key = re.sub("[-_ ]", "", k).casefold()
            if (
                key == "privatekey"
                and obj.get("type") == "ssh"
                and not (isinstance(child, str) and child.startswith("-----BEGIN "))
            ):
                raise Problem("SSH 私钥须直接提供，不能依赖外部文件")
            if key in DEPENDENCIES or key.endswith(("command", "script")) or k.endswith("-file"):
                if (
                    key in {"certificate", "clientcertificate", "clientkey", "ca"}
                    and isinstance(child, str)
                    and child.startswith("-----BEGIN ")
                ):
                    continue
                raise Problem("节点不得依赖其他代理、外部文件或命令")
            independent(child)


def parse(text):
    try:
        if any(isinstance(t, yaml.tokens.AliasToken) for t in yaml.scan(text)):
            raise ValueError
        obj = yaml.load(text, Loader=UniqueLoader)
        json.dumps(obj, allow_nan=False).encode()
        if not isinstance(obj, dict):
            raise ValueError
    except (ValueError, TypeError, yaml.YAMLError, RecursionError, OverflowError):
        raise Problem("请输入单个 YAML 映射，检查缩进、重复键及参数类型") from None
    return validate(obj)


def validate(obj):
    if not isinstance(obj, dict):
        raise Problem("节点必须是单个映射")
    independent(obj)
    name, proto, server = (obj.get(k) for k in ("name", "type", "server"))
    if not all(isinstance(v, str) and v.strip() for v in (name, proto, server)):
        raise Problem("请填写 name、type 和 server")
    if (
        not re.fullmatch(r"[a-z0-9-]+", proto)
        or proto in LOCAL_TYPES
        or re.search(r"[\s/@?#]", server)
        or "://" in name
    ):
        raise Problem("请使用独立远程代理协议和有效的名称、服务器地址")
    port = obj.get("port")
    ports = obj.get("ports")
    if port is not None and (
        not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535
    ):
        raise Problem("节点端口应为 1～65535 的整数")
    if port is None or ports is not None:
        if not isinstance(ports, str) or not re.fullmatch(r"[0-9,:\-]+", ports):
            raise Problem("请填写有效的节点端口或范围")
    return dict(name=name, protocol=proto, params=obj)
