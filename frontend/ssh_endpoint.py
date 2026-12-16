"""Connection data shared by profile validation, host trust and the OpenSSH client."""
from ipaddress import IPv6Address
import re

from local_subagents import InvalidProfile

USER = r"[A-Za-z0-9_][A-Za-z0-9._+-]{0,127}"
HOST = r"[A-Za-z0-9][A-Za-z0-9._-]{0,252}"
OPTIONAL = ("proxyJump", "identityName")


def check_address(host):
    if not isinstance(host, str) or not host.isascii() or "%" in host:
        raise InvalidProfile("请核对 SSH 主机地址")
    if re.fullmatch(HOST, host):
        return
    try:
        IPv6Address(host)
    except ValueError as e:
        raise InvalidProfile("请填写主机名、IPv4 或无方括号的 IPv6 地址") from e


def check_jump(value):
    match = re.fullmatch(rf"(?:{USER}@)?(?P<host>\[[0-9a-fA-F:.]+\]|{HOST})(?::(?P<port>[0-9]{{1,5}}))?", value)
    if not match or value.casefold() == "none" or not 1 <= int(match["port"] or "22") <= 65535:
        raise InvalidProfile("跳板机格式应为 [用户@]主机[:端口]，IPv6 地址请加方括号")
    name = match["host"]
    if name.startswith("[") and ":" not in name:
        raise InvalidProfile("跳板机地址无效")
    check_address(name.strip("[]"))


def validate(row):
    check_address(row.get("hostName"))
    if not isinstance(row.get("user"), str) or not re.fullmatch(USER, row["user"]):
        raise InvalidProfile("SSH 用户名无效")
    if type(row.get("port")) is not int or not 1 <= row["port"] <= 65535:
        raise InvalidProfile("端口应为 1 至 65535")
    for name in OPTIONAL:
        if name in row and (not isinstance(row[name], str) or not row[name]):
            raise InvalidProfile("请核对 SSH 连接选项")
    if "proxyJump" in row:
        check_jump(row["proxyJump"])
    if "identityName" in row and not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,126}", row["identityName"]):
        raise InvalidProfile("请只填写 SSH 客户端 ~/.ssh/ 下的密钥文件名，不要粘贴密钥或路径")
