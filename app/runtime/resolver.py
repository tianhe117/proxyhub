"""Mihomo connection settings allowed inside a subscription Provider."""

from ..models import Problem

# Never import listeners, interception, rule engines or resource providers.
SERVERS = {
    "nameserver",
    "default-nameserver",
    "proxy-server-nameserver",
    "direct-nameserver",
    "fallback",
}
POLICIES = {"nameserver-policy", "proxy-server-nameserver-policy"}
DNS_KEYS = (
    SERVERS
    | POLICIES
    | {
        "enable",
        "ipv6",
        "ipv6-timeout",
        "use-hosts",
        "use-system-hosts",
        "prefer-h3",
        "cache-algorithm",
        "cache-size",
        "enhanced-mode",
        "fake-ip-range",
        "fake-ip-range6",
        "fake-ip-filter",
        "fake-ip-filter-mode",
        "fake-ip-ttl",
        "fallback-filter",
        "direct-nameserver-follow-policy",
    }
)
OPTIONS = {
    "h3",
    "skip-cert-verify",
    "ecs",
    "ecs-override",
    "disable-ipv4",
    "disable-ipv6",
    "DIRECT",
}


def environment(doc):
    result = {k: doc[k] for k in ("hosts", "ipv6") if k in doc}
    if "dns" not in doc:
        return result
    dns = doc["dns"]
    if not isinstance(dns, dict):
        raise Problem("DNS 配置应为映射")
    if dns.get("respect-rules"):
        raise Problem("DNS 依赖订阅路由规则，无法独立应用")
    config = {k: v for k, v in dns.items() if k in DNS_KEYS}
    servers = []
    for k in SERVERS & config.keys():
        if not isinstance(config[k], list):
            raise Problem("DNS 服务器应为列表")
        servers.extend(config[k])
    for k in POLICIES & config.keys():
        if not isinstance(config[k], dict):
            raise Problem("DNS 策略应为映射")
        for name, items in config[k].items():
            if "geosite:" in name.lower() or "rule-set:" in name.lower():
                raise Problem("DNS 策略依赖外部规则资源")
            servers.extend(items if isinstance(items, list) else [items])
    for server in servers:
        if not isinstance(server, str):
            raise Problem("DNS 服务器地址无效")
        for option in server.partition("#")[2].split("&"):
            if option and option.partition("=")[0] not in OPTIONS:
                raise Problem("DNS 上游依赖其他代理或不支持的参数")
    fallback = config.get("fallback-filter", {})
    if (
        not isinstance(fallback, dict)
        or fallback.get("geosite")
        or (config.get("fallback") and fallback.get("geoip", True))
    ):
        raise Problem("DNS 回退策略依赖外部地理资源")
    filters = str(config.get("fake-ip-filter", [])).lower()
    if any(k in filters for k in ("geosite", "rule-set", "geoip")):
        raise Problem("DNS 过滤依赖外部规则资源")
    result["dns"] = config
    return result
