import json
import math
import re
from typing import ClassVar

import yaml

from . import mihomo
from .mihomo import Problem


class Loader(yaml.SafeLoader):
    # Restrict implicit scalar conversion to JSON-like values, e.g. keep on/no as strings.
    yaml_implicit_resolvers: ClassVar = {}

    def construct_mapping(self, node, deep=False):
        result = {}
        for key, value in node.value:
            name = self.construct_object(key, deep=True)
            if not isinstance(name, str) or name in result:
                raise Problem(f"第 {key.start_mark.line + 1} 行存在重复键或非字符串键")
            result[name] = self.construct_object(value, deep=True)
        return result


for kind, pattern in {
    "bool": r"(?i:true|false)",
    "int": r"-?(?:0|[1-9][0-9]*)",
    "float": r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+(?:[eE][+-]?[0-9]+)?|[eE][+-]?[0-9]+)",
    "null": r"(?i:null|~|)",
}.items():
    Loader.add_implicit_resolver(
        "tag:yaml.org,2002:" + kind, re.compile(pattern + r"\Z"), None
    )


class Dumper(yaml.SafeDumper):
    # Quote strings such as "1e3" that our loader would otherwise turn into numbers.
    yaml_implicit_resolvers = Loader.yaml_implicit_resolvers


def dump(node):
    return yaml.dump(node, Dumper=Dumper, allow_unicode=True, sort_keys=False)


def parse(text):
    if len(text) > 1024 * 1024:
        raise Problem("单节点 YAML 超过 1 MiB")
    return load_yaml(text, single=True)


def load_yaml(text, single=False):
    try:
        node = yaml.load(text, Loader=Loader)
        if single:
            validate(node)
        else:
            check_tree(node, document=True)
        # Combine surrogate pairs from JSON-style YAML escapes before UTF-8 encoding.
        node = json.loads(json.dumps(node))
        json.dumps(node, ensure_ascii=False).encode()
        return node
    except yaml.YAMLError as exc:
        pos = getattr(exc, "problem_mark", None)
        location = f"第 {pos.line + 1} 行第 {pos.column + 1} 列" if pos else ""
        raise Problem(location + " YAML 格式或标签无效") from None
    except (ValueError, RecursionError, TypeError, KeyError, OverflowError):
        raise Problem("YAML 类型或层级无效，请给字符串加引号") from None


def check_tree(node, document=False):
    budget = (32 if document else 1) * 1024 * 1024

    def visit(value, depth, headers=False):
        nonlocal budget
        budget -= 16 + (len(value) if isinstance(value, str) else 0)
        if depth > 32 or budget < 0:
            raise Problem("节点嵌套过深、循环引用或展开过大")
        if isinstance(value, dict):
            for key, child in value.items():
                visit(key, depth + 1)
                if document or headers:
                    # Header names are data. Still check nested values and size limits.
                    visit(child, depth + 1)
                    continue
                field = key.lower().replace("_", "-")
                if field in {
                    "dialer-proxy",
                    "dialerproxy",
                    "proxy",
                    "proxy-provider",
                    "proxy-providers",
                    "use",
                    "proxies",
                    "listeners",
                    "rules",
                    "external-controller",
                    "command",
                    "cmd",
                    "exec",
                    "script",
                    "file",
                    "certificate",
                    "private-key-path",
                    "client-cert",
                    "client-key",
                    "ca",
                    "ca-str",
                    "key-path",
                    "config-path",
                    "plugin-path",
                } or field.endswith("-file"):
                    raise Problem("节点不能依赖其他代理、外部文件、命令或全局配置")
                visit(child, depth + 1, headers=field == "headers")
        elif isinstance(value, list):
            for child in value:
                visit(child, depth + 1)
        elif (
            type(value) not in (str, int, bool, float, type(None))
            or isinstance(value, float)
            and not math.isfinite(value)
        ):
            raise Problem("节点包含不支持的 YAML 类型")

    visit(node, 0)


def validate(node):
    if not isinstance(node, dict):
        raise Problem("请提供单个节点对象")
    check_tree(node)
    for key in ("name", "type", "server"):
        if not isinstance(node.get(key), str) or not node[key].strip():
            raise Problem(f"{key} 需要非空字符串，请检查或加引号")
    if "@" in node["server"] or "://" in node["server"]:
        raise Problem("server 仅接受服务器名称或地址")
    if node["type"].lower() in {
        "direct",
        "reject",
        "reject-drop",
        "dns",
        "pass",
        "compatible",
        "selector",
        "select",
        "fallback",
        "url-test",
        "load-balance",
        "relay",
    }:
        raise Problem("只支持独立的远程代理节点")
    if "port" in node:
        port = node["port"]
        if isinstance(port, str) and re.fullmatch("[0-9]+", port):
            port = int(port.lstrip("0") or "0") if len(port.lstrip("0")) <= 5 else 0
        if type(port) is not int or not 1 <= port <= 65535:
            raise Problem("port 必须是 1～65535 的整数")
    elif not node.get("ports"):
        raise Problem("缺少 port 或 ports")


def checked(root, text):
    node = parse(text)
    version, error = mihomo.probe(root / "bin/mihomo")
    if not version:
        raise Problem(error, "core_unavailable", 503)
    mihomo.check(
        root, {"proxies": [node | {"name": "node-1"}], "rules": ["MATCH,REJECT"]}
    )
    return node


def public(node):
    result = {key: node.get(key) for key in ("name", "type", "server", "port")}
    if isinstance(node.get("ports"), str):
        result["ports"] = node["ports"]
    return result
